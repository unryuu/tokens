"""Private, configured Git activity and approximate main-branch code inventory."""
import collections
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess

EXTENSIONS = set('.py .js .jsx .ts .tsx .mjs .cjs .java .kt .kts .go .rs .c .h .cc .cpp .hpp .m .mm .swift .rb .php .sh .zsh .bash .ps1 .bat .cmd .sql .html .css .scss .vue .svelte .dart .lua .r .cs .fs .ex .exs .erl .hs .scala .pl .graphql .proto'.split())
SKIP = {'node_modules','vendor','dist','build','generated','coverage','backups','reports','statistics','.venv','venv','__pycache__','from-prod','candidate','unpackage'}
THIRD_PARTY = ('/uni_modules/','/components/u-charts/','/components/qiun-data-charts/','/components/qiun-error/','/components/qiun-loading/','/addons/shopro/','/addons/simditor/','/addons/epay/','/addons/smsbao/','/extend/fast/','/application/admin/command/min/r.js')
TZ = dt.timezone(dt.timedelta(hours=8))


def git(repo, *args):
    p = subprocess.run(['git', '-C', str(repo), *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode:
        raise RuntimeError(p.stderr.decode('utf-8', 'replace').strip())
    return p.stdout


def eligible(path):
    lower = '/' + path.lower()
    return (os.path.splitext(lower)[1] in EXTENSIONS and not SKIP.intersection(lower.split('/'))
            and not lower.endswith(('.min.js', '.min.css')))


def collect(config, now=None):
    now = now or dt.datetime.now(TZ)
    year = now.astimezone(TZ).year
    emails = {s.lower() for s in config['author_emails']}
    commits = {}
    blobs = set()
    groups = collections.defaultdict(list)
    projects, errors = [], []
    for entry in config['projects']:
        repo = Path(entry['path']).expanduser()
        name = entry.get('name', repo.name)
        result = {'name': name, 'path': str(repo), 'code_included': entry.get('include_code', True),
                  'code_lines': 0, 'commits': 0, 'code_files': 0, 'exact_duplicate_lines': 0,
                  'similar_duplicate_lines': 0, 'third_party_lines': 0}
        try:
            # Author timestamps, not checkout times; include all reachable local refs, omit merges.
            log = git(repo, 'log', '--all', '--no-merges', '--format=%H%x09%ae%x09%aI').decode('utf-8', 'replace')
            for line in log.splitlines():
                fields = line.split('\t')
                if len(fields) != 3 or fields[1].lower() not in emails:
                    continue
                try:
                    stamp = dt.datetime.fromisoformat(fields[2]).astimezone(TZ)
                except ValueError:
                    continue
                if stamp.year not in (year, year - 1) or fields[0] in commits:
                    continue
                commits[fields[0]] = {'date': stamp.date().isoformat(), 'project': name}
                if stamp.year == year:
                    result['commits'] += 1
            if result['code_included']:
                refs = git(repo, 'for-each-ref', '--format=%(refname)', 'refs/heads/main', 'refs/heads/master').decode().splitlines()
                ref = 'refs/heads/main' if 'refs/heads/main' in refs else ('refs/heads/master' if 'refs/heads/master' in refs else None)
                if not ref:
                    raise RuntimeError('没有本地 main 或 master 分支')
                result['code_ref'] = ref
                result['code_revision'] = git(repo, 'rev-parse', ref).decode().strip()
                rows = []
                for raw in git(repo, 'ls-tree', '-r', '-z', ref).split(b'\0'):
                    if not raw:
                        continue
                    meta, raw_path = raw.split(b'\t', 1)
                    mode, kind, sha = meta.split()
                    path = raw_path.decode('utf-8', 'surrogateescape')
                    if kind == b'blob' and eligible(path):
                        rows.append((path, sha.decode('ascii')))
                rows.sort(key=lambda row: (row[0].count('/'), row[0]))
                if rows:
                    proc = subprocess.Popen(['git', '-C', str(repo), 'cat-file', '--batch'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    output, err = proc.communicate(('\n'.join(sha for _, sha in rows) + '\n').encode('ascii'))
                    if proc.returncode:
                        raise RuntimeError(err.decode('utf-8', 'replace'))
                    pos = 0
                    for path, sha in rows:
                        end = output.index(b'\n', pos)
                        header = output[pos:end].split()
                        if len(header) != 3:
                            raise RuntimeError('无法读取 Git 文件对象')
                        size = int(header[2]); pos = end + 1
                        content = output[pos:pos + size]; pos += size + 1
                        if b'\0' in content:
                            continue
                        lines = content.splitlines(); n = len(lines)
                        if sha in blobs:
                            result['exact_duplicate_lines'] += n
                            continue
                        blobs.add(sha)
                        if any(fragment in '/' + path.lower() for fragment in THIRD_PARTY):
                            result['third_party_lines'] += n
                            continue
                        filename = re.sub(r'\.(candidate|production|prod|test|before|after|backup|bak|new|old)(?=\.)', '', os.path.basename(path).lower())
                        signature = {line.strip() for line in lines if len(line.strip()) >= 12}
                        if n >= 40 and len(signature) >= 15:
                            similar = any(abs(n - length) <= max(n, length) * .5 and len(signature & other) / max(len(signature), len(other)) >= .70 for length, other in groups[filename])
                            if similar:
                                result['similar_duplicate_lines'] += n
                                continue
                            groups[filename].append((n, signature))
                        result['code_lines'] += n
                        result['code_files'] += 1
        except (OSError, RuntimeError, ValueError) as error:
            errors.append({'project': name, 'error': str(error)})
        projects.append(result)
    by_year = collections.Counter(v['date'][:4] for v in commits.values())
    by_day = collections.Counter(v['date'] for v in commits.values())
    return {'generated_at': now.astimezone(TZ).isoformat(), 'year': year,
            'commits_by_year': dict(sorted(by_year.items())), 'commits_by_day': dict(sorted(by_day.items())),
            'code_lines': sum(p['code_lines'] for p in projects), 'projects': projects, 'errors': errors,
            'notes': ['提交按作者邮箱、北京时间和提交哈希去重，包含所有本地分支，不含合并提交。',
                      '代码为当前本地主线已提交的代码文件行数估算，含空行、注释和测试；不代表累计新增或个人独立编写行数。',
                      '排除部分第三方目录、完全相同文件，以及同名且内容高度相似的文件；规则可能漏判或误判，代码归属按项目配置。',
                      '仅统计配置中这台电脑可读取的仓库，不自动合并其他设备；工作区未提交变更不在代码量内。']}


def write_report(root, report_dir):
    config_path = root / '.local/git-stats.json'
    if not config_path.exists():
        return None
    config = json.loads(config_path.read_text(encoding='utf-8'))
    result = collect(config)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / 'git-statistics.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    lines = ['# Git 年度统计', '', '统计时间：' + result['generated_at'], '',
             f"{result['year']} 年非合并提交：**{result['commits_by_year'].get(str(result['year']), 0):,} 次**。",
             f"当前主线代码量估算：**{result['code_lines']:,} 行**。", '', '| 项目 | 今年提交 | 主线代码行 |', '|---|---:|---:|']
    for p in sorted(result['projects'], key=lambda x: -x['code_lines']):
        code = f"{p['code_lines']:,}" if p['code_included'] else '不计外部源码'
        lines.append(f"| {p['name'].replace('|', '｜')} | {p['commits']:,} | {code} |")
    lines += ['', *result['notes'], '']
    if result['errors']:
        lines += ['## 未能读取', ''] + [f"- {e['project']}：{e['error']}" for e in result['errors']] + ['']
    (report_dir / 'Git年度统计.md').write_text('\n'.join(lines), encoding='utf-8')
    return result
