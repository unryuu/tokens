"""OpenCode conversation snapshots. Never copy the login database wholesale."""
import contextlib
import json
import sqlite3
import tempfile
from pathlib import Path

TABLES = ('session_v2', 'session_message', 'session_part', 'instruction_blob',
          'instruction_state', 'instruction_entry', 'blob_v2', 'blob_ref',
          'session', 'message', 'part')


def snapshot(source, target):
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        staged = Path(folder) / 'chat.db'
        _extract(source, staged)
        staged.replace(target)


def _extract(source, target):
    # One read transaction includes committed WAL pages. Only copy chat tables.
    uri = source.resolve().as_uri() + '?mode=ro'
    with contextlib.closing(sqlite3.connect(target, uri=True)) as db:
        db.execute('ATTACH DATABASE ? AS src', (uri,))
        db.execute('BEGIN')
        names = {r[0] for r in db.execute("SELECT name FROM src.sqlite_master WHERE type='table'")}
        if not names.intersection(('session_message', 'message')):
            raise ValueError('Unrecognized OpenCode conversation database')
        for table in TABLES:
            if table in names:
                db.execute(f'CREATE TABLE main."{table}" AS SELECT * FROM src."{table}"')
        if 'automation' in names:
            db.execute('CREATE TABLE automation_sessions AS SELECT DISTINCT session_id FROM src.automation')
        db.commit()


def is_database(entry):
    return (entry['app'] in ('other-agent', 'opencode')
            and entry['path'].replace('\\', '/').split('/')[-1] == 'opencode.db')


def records(path, errors, *, prompts=False):
    uri = path.resolve().as_uri() + '?mode=ro&immutable=1'
    try:
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'session_message' not in tables:
                return  # Legacy message/part storage is archived only.
            automated = set()
            if prompts:
                automated.update(r[0] for r in db.execute('SELECT id FROM session_v2 WHERE parent_id IS NOT NULL'))
                for table in ('automation_sessions', 'automation'):
                    if table in tables:
                        automated.update(r[0] for r in db.execute(f'SELECT session_id FROM {table}'))
            types = "('user')" if prompts else "('assistant','compaction')"
            for mid, sid, typ, created, raw in db.execute(
                    f'SELECT id,session_id,type,time_created,data FROM session_message WHERE type IN {types}'):
                try:
                    data = json.loads(raw)
                    timestamp = (data.get('time') or {}).get('created') or created
                    if prompts:
                        display = (data.get('metadata') or {}).get('displayText')
                        yield dict(id=mid, timestamp=timestamp, text=display or data.get('text'),
                                   displayed=bool(display), automated=sid in automated)
                        continue
                    tokens = data.get('tokens')
                    if not tokens:
                        continue
                    cache = tokens.get('cache') or {}
                    def count(obj, name):
                        value = obj.get(name, 0)
                        if type(value) is not int or value < 0:
                            raise ValueError('Invalid token count')
                        return value
                    read, write = count(cache, 'read'), count(cache, 'write')
                    usage = dict(input_tokens=count(tokens, 'input') + read + write,
                                 output_tokens=count(tokens, 'output') + count(tokens, 'reasoning'),
                                 cached_input_tokens=read, cache_write_input_tokens=write)
                    yield dict(timestamp=timestamp, message=dict(id=mid, usage=usage,
                               model=(data.get('model') or {}).get('id')))
                except (ValueError, TypeError, AttributeError):
                    errors.append(dict(path=str(path), error='Invalid OpenCode message', id=mid))
    except sqlite3.Error as error:
        errors.append(dict(path=str(path), error=str(error)))
