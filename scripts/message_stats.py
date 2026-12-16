"""Count identifiable human prompts from backed-up agent transcripts, locally."""
import collections
import contextlib
import hashlib
import json
from pathlib import Path
import re
import daily
import opencode_db
import message_model

APPS = {'codex', 'claude', 'workbuddy', 'codebuddy', 'antigravity', 'opencode'}
SYSTEM_PREFIX = re.compile(r'^\s*(?:<task-notification\b|<teammate-message\b|<system-reminder\b|<local-command-|<command-name>|<command-message>|<user-prompt-submit-hook|<environment_context>|# AGENTS\.md instructions)', re.I)


def text_blocks(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return '\n'.join(part.get('text', '') for part in value if isinstance(part, dict) and part.get('type') in ('text', 'input_text') and isinstance(part.get('text'), str))
    return ''


def classify(row, app, session, source_kind):
    """Return (classification, timestamp, identity, text), or None for non-message records."""
    typ = row.get('type')
    if app == 'opencode':
        text = text_blocks(row.get('text'))
        if not text.strip():
            return None
        kind = 'likely' if row['displayed'] else 'uncertain'
        if row['automated'] or SYSTEM_PREFIX.match(text):
            kind = 'automated'
        return kind, row['timestamp'], [app, row['id']], text
    if app == 'codex':
        payload = row.get('payload') or {}
        if typ != 'response_item' or payload.get('type') != 'message' or payload.get('role') != 'user':
            return None
        meta = payload.get('internal_chat_message_metadata_passthrough') or {}
        kinds = meta.get('content_item_kinds')
        content = payload.get('content') or []
        if not isinstance(content, list):
            return None
        if isinstance(kinds, list):
            if len(kinds) != len(content):
                return None
            text = text_blocks([part for kind, part in zip(kinds, content) if kind == 'user.text'])
        else:
            text = text_blocks(content)
        if not text.strip():
            return None
        kind = 'human' if source_kind == 'user' and isinstance(kinds, list) else 'uncertain'
        if source_kind in ('automation', 'subagent'):
            kind = 'automated'
        if SYSTEM_PREFIX.match(text):
            kind = 'automated'
        identity = ['codex', meta.get('turn_id') or session, meta.get('create_time') or row.get('timestamp'), text]
        return kind, row.get('timestamp'), identity, text
    if app == 'claude':
        if typ != 'user' or row.get('isSidechain'):
            return None
        message = row.get('message') or {}
        text = text_blocks(message.get('content')) if isinstance(message, dict) else ''
        if not text.strip():
            return None
        origin = row.get('origin') or {}
        origin = origin.get('kind') if isinstance(origin, dict) else None
        turn = row.get('turnOrigin')
        if origin in ('peer', 'task-notification') or turn in ('peer', 'scheduled', 'task_notification') or row.get('promptSource') == 'system' or SYSTEM_PREFIX.match(text):
            kind = 'automated'
        elif origin == 'human' or turn == 'human':
            kind = 'human'
        else:
            kind = 'uncertain'
        return kind, row.get('timestamp'), ['claude', row.get('uuid') or [row.get('sessionId') or session, row.get('timestamp'), text]], text
    if app == 'antigravity':
        if typ != 'USER_INPUT' or row.get('source') != 'USER_EXPLICIT':
            return None
        text = text_blocks(row.get('content'))
        if not text.strip():
            return None
        return 'uncertain', row.get('created_at'), ['antigravity', session, row.get('step_index')], text
    if typ != 'message' or row.get('role') != 'user':
        return None
    text = text_blocks(row.get('content'))
    if not text.strip():
        return None
    provider = row.get('providerData') or {}
    kind = 'automated' if provider.get('isMeta') or provider.get('isCompactInternal') or provider.get('isSummary') or SYSTEM_PREFIX.match(text) else 'uncertain'
    return kind, row.get('timestamp'), [app, row.get('id') or [row.get('sessionId') or session, row.get('timestamp'), text]], text


def collect_history(root, snapshot, manifest, read_records, materialize=None, open_entry=None):
    materialize = materialize or (lambda folder, entry: contextlib.nullcontext(folder / entry['path']))
    events = {}; seen_files = set(); errors = []; skipped = collections.Counter()
    manifests = [(snapshot, manifest)]
    for path in sorted((root / 'backups').glob('*/manifest.json')):
        if path.parent != snapshot:
            manifests.append((path.parent, json.loads(path.read_text(encoding='utf-8'))))
    for folder, manifest in manifests:
        for entry in manifest['files']:
            app = entry.get('app'); path = folder / entry['path']; source = str(entry.get('source', '')).replace('\\', '/')
            if opencode_db.is_database(entry):
                app = 'opencode'
            elif app not in APPS or app == 'opencode' or not path.name.endswith(('.jsonl', '.jsonl.zst')) or '/traces/' in source:
                continue
            if app == 'codex' and not path.name.startswith('rollout-'):
                continue
            if app == 'claude' and (path.name == 'history.jsonl' or '/subagents/' in source):
                continue
            session = daily.antigravity_session(source) if app == 'antigravity' else path.name.removesuffix('.zst').removesuffix('.jsonl')[-36:]
            if app == 'antigravity' and session is None:
                continue
            file_key = (app, entry.get('sha256'), session if app == 'antigravity' else None)
            if entry.get('sha256') and file_key in seen_files:
                continue
            seen_files.add(file_key)
            try:
                if open_entry and 'chunks' in entry and path.name.endswith('.jsonl'):
                    cm = contextlib.nullcontext((path, open_entry(entry)))
                else:
                    @contextlib.contextmanager
                    def local_file():
                        with materialize(folder, entry) as resolved:
                            yield resolved, None
                    cm = local_file()
                with cm as (resolved, stream):
                    source_kind = None
                    rows = (opencode_db.records(resolved, errors, prompts=True) if app == 'opencode'
                            else read_records(resolved, errors, stream=stream))
                    for row in rows:
                        if app == 'codex' and row.get('type') == 'session_meta':
                            payload = row.get('payload') or {}; session = payload.get('id') or payload.get('session_id') or session
                            source_kind = payload.get('thread_source')
                            if isinstance(payload.get('source'), dict) and 'subagent' in payload['source']:
                                source_kind = 'subagent'
                            continue
                        candidate = classify(row, app, session, source_kind)
                        if candidate is None:
                            continue
                        kind, timestamp, identity, text = candidate
                        # Keep the original identity stable across versions of the renderer.
                        key = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
                        text = re.sub(r'<in-app-browser-context\b.*?</in-app-browser-context>', '', text, flags=re.S).strip()
                        if app == 'antigravity':
                            body = re.search(r'<USER_REQUEST>(.*?)</USER_REQUEST>', text, re.S)
                            if body:
                                text = body[1].strip()
                            elif '<USER_REQUEST>' in text:
                                text = text.split('<USER_REQUEST>',1)[1].split('<ADDITIONAL_METADATA>',1)[0].strip()
                        if not text:
                            continue
                        eligible = (kind == 'uncertain' and (app == 'codex' or
                                    (app == 'antigravity' and '/antigravity/brain/' in source.lower()))
                                    and not text.startswith('<') and not row.get('truncated_fields')
                                    and not (len(text)>=200 and re.search('只读|禁止|输出|先读|用户|工作目录|任务目标', text)))
                        rank = (kind == 'human', kind == 'automated', not row.get('truncated_fields'), len(text))
                        if key not in events or rank > events[key]['rank']:
                            events[key] = dict(category=kind, app=app, date=daily.day(timestamp),
                                               characters=sum(not c.isspace() for c in text),
                                               han=len(re.findall('[一-鿿]', text)), text=text, rank=rank,
                                               train=not SYSTEM_PREFIX.match(text), eligible=eligible)
            except (OSError, RuntimeError, ValueError, KeyError) as error:
                skipped[app] += 1
                errors.append({'path': str(path), 'error': str(error)})
    trained = message_model.estimate(events)
    for event in events.values():
        for field in ('text', 'rank', 'train', 'eligible'):
            del event[field]
    return events, errors, dict(skipped), trained


LABELS = {'human':'明确人工', 'likely':'疑似人工', 'automated':'自动任务或代理消息', 'uncertain':'来源待确认'}
FIELDS = {'category', 'app', 'date', 'characters', 'han'}
PRIORITY = {'uncertain':0, 'likely':1, 'human':3, 'automated':2}


def combine(events, incoming):
    for key, event in incoming.items():
        if (not re.fullmatch('[a-f0-9]{64}', key) or not isinstance(event, dict)
                or set(event) != FIELDS or event['app'] not in APPS
                or event['category'] not in LABELS
                or not re.fullmatch(r'unknown|\d{4}-\d{2}-\d{2}', event['date'])
                or any(type(event[f]) is not int for f in ('han','characters'))
                or not 0 <= event['han'] <= event['characters']):
            raise ValueError('Invalid message ledger entry')
        def rank(e):
            return PRIORITY[e['category']], e['characters'], e['han'], e['date'], e['app']
        if key not in events or rank(event) > rank(events[key]):
            events[key] = event


def read_ledger(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    if data.get('version') != 1 or not isinstance(data.get('events'), dict):
        raise ValueError('Incompatible message ledger')
    events = {}
    combine(events, data['events'])
    return events


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2)+'\n', encoding='utf-8')
    temp.replace(path)


def export(root, report_dir):
    events = read_ledger(report_dir/'message-events.json')
    path = root/'statistics/devices'/daily.local_device(root)['device_id']/'message-events.json'
    previous = read_ledger(path) if path.exists() else {}
    previous.update(events)
    write_json(path, dict(version=1, events=previous))
    merge(root)
    return path


def summarize(events):
    def count(rows):
        return dict(messages=len(rows), **{f:sum(e[f] for e in rows) for f in ('characters','han')})
    return {name:count([e for e in events.values() if e['category'] in kinds])
            for name,kinds in [('conservative',('human',)), ('estimated',('human','likely'))]}


def describe(summary):
    return [f"{label} {v['messages']:,} 条，{v['characters']:,} 字符，其中汉字 {v['han']:,} 个。"
            for label,v in [('保守',summary['conservative']), ('估计',summary['estimated'])]]


def merge(root, local=None):
    events = {}
    paths = sorted((root/'statistics/devices').glob('*/message-events.json'))
    current = daily.local_device(root)['device_id'] if local is not None else None
    duplicates = 0
    for path in paths:
        incoming = read_ledger(path)
        if path.parent.name == current:
            for key in local:
                incoming.pop(key, None)
        duplicates += len(events.keys() & incoming.keys())
        combine(events, incoming)
    if local is not None:
        duplicates += len(events.keys() & local.keys())
        combine(events, local)
    devices = len({p.parent.name for p in paths} | ({current} if current else set()))
    result = dict(devices=devices, duplicates=duplicates, **summarize(events))
    if local is None and paths:
        write_json(root/'statistics/message-summary.json', result)
    return result


def write_report(root, snapshot, manifest, read_records, report_dir, materialize=None, open_entry=None):
    events, errors, skipped, trained = collect_history(root, snapshot, manifest, read_records, materialize, open_entry)
    totals = collections.defaultdict(collections.Counter)
    days = collections.defaultdict(collections.Counter)
    for e in events.values():
        key = (e['category'], e['app'])
        for counter in (totals[key], days[(e['date'],)+key]):
            counter.update(messages=1, characters=e['characters'], han=e['han'])
    combined = merge(report_dir.parent.parent if report_dir.parent.name == 'reports' else root, events)
    result = dict(snapshot=snapshot.name, local=summarize(events), combined=combined, trained=trained,
                  totals=[dict(category=k[0],app=k[1],**v) for k,v in sorted(totals.items())],
                  daily=[dict(date=k[0],category=k[1],app=k[2],**v) for k,v in sorted(days.items())],
                  read_errors=len(errors), skipped_files_by_app=skipped)
    write_json(report_dir/'message-statistics.json',result)
    if not errors:
        write_json(report_dir/'message-events.json',dict(version=1,events=events))
    lines = ['# 编程 Agent 消息统计','','## 本机备份','',*describe(result['local']),'',
             f"## 本机与已导入消息账本合计（{combined['devices']} 台，去重 {combined['duplicates']:,} 条）",
             '',*describe(combined),'','## 本机明细','',
             '| 分类 | 软件 | 消息数 | 字符数 | 汉字 |','|---|---|---:|---:|---:|']
    for row in result['totals']:
        lines.append(f"| {LABELS[row['category']]} | {row['app']} | {row['messages']:,} | {row['characters']:,} | {row['han']:,} |")
    lines += ['', '保守只计明确人工，估计另加疑似人工。按发送来源统计，可能包含粘贴内容。文风判断可能误分。',
              '字符包含标点、英文、数字，排除空白。汉字按基本汉字区统计。按消息身份去重，重写身份的副本可能重复。',
              '只有 Token 数据的设备未计入。逐日明细见 message-statistics.json。',
              f'读取异常 {len(errors)}。']
    if not trained:
        lines.append('本机未运行文风分类，估计数仍包含按来源识别的疑似人工消息。')
    (report_dir/'消息统计.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return result
