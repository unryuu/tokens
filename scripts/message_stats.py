"""Count identifiable human prompts from backed-up agent transcripts, locally."""
import collections
import contextlib
import hashlib
import json
from pathlib import Path
import re
import daily

APPS = {'codex', 'claude', 'workbuddy', 'codebuddy', 'antigravity'}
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
            if app not in APPS or not path.name.endswith(('.jsonl', '.jsonl.zst')) or '/traces/' in source:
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
                    for row in read_records(resolved, errors, stream=stream):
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
                        key = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
                        event = {'category': kind, 'app': app, 'date': daily.day(timestamp), 'characters': sum(not c.isspace() for c in text)}
                        # Explicit source metadata takes precedence over uncertain old copies.
                        if key not in events or (events[key]['category'] == 'uncertain' and kind != 'uncertain'):
                            events[key] = event
            except (OSError, RuntimeError, ValueError, KeyError) as error:
                skipped[app] += 1
                errors.append({'path': str(path), 'error': str(error)})
    return events, errors, dict(skipped)


def write_report(root, snapshot, manifest, read_records, report_dir, materialize=None, open_entry=None):
    events, errors, skipped = collect_history(root, snapshot, manifest, read_records, materialize, open_entry)
    totals = collections.defaultdict(lambda: collections.Counter())
    daily_totals = collections.defaultdict(lambda: collections.Counter())
    for event in events.values():
        key = (event['category'], event['app']); totals[key]['messages'] += 1; totals[key]['characters'] += event['characters']
        key = (event['date'], event['category'], event['app']); daily_totals[key]['messages'] += 1; daily_totals[key]['characters'] += event['characters']
    result = {'snapshot': snapshot.name, 'totals': [{'category': k[0], 'app': k[1], **v} for k, v in sorted(totals.items())],
              'daily': [{'date': k[0], 'category': k[1], 'app': k[2], **v} for k, v in sorted(daily_totals.items())],
              'read_errors': len(errors), 'skipped_files_by_app': skipped}
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / 'message-statistics.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    labels = {'human': '明确人工', 'automated': '自动任务或代理消息', 'uncertain': '来源待确认'}
    combined = collections.defaultdict(collections.Counter)
    for row in result['totals']:
        combined[row['category']]['messages'] += row['messages']
        combined[row['category']]['characters'] += row['characters']
    lines = ['# 编程 Agent 消息统计', '', '范围：本机已有备份及保留的历史版本；并非所有电脑。', '']
    for category in ('human', 'automated', 'uncertain'):
        values = combined[category]
        lines.append(f"{labels[category]}：{values['messages']:,} 条，{values['characters']:,} 字符。")
    lines += ['', '| 来源分类 | 软件 | 消息数 | 字符数 |', '|---|---|---:|---:|']
    for row in result['totals']:
        lines.append(f"| {labels[row['category']]} | {row['app']} | {row['messages']:,} | {row['characters']:,} |")
    lines += ['', '字符数按非空白 Unicode 字符计算，包含标点、英文和数字；图片及附件内容不计。',
              '明确人工仅计有人工来源标记的记录；自动任务、代理间消息单列，来源不明不并入明确人工。',
              '部分软件不记录来源，或者无法可靠识别转发与自动启动；旧版、其他软件和未备份会话可能缺失。',
              '相同消息按记录身份去重；导入或改写后缺少相同身份时可能重复。日志正文不写入本报告。',
              f'读取异常：{len(errors)}。逐日统计见 message-statistics.json。', '']
    (report_dir / '消息统计.md').write_text('\n'.join(lines), encoding='utf-8')
    return result
