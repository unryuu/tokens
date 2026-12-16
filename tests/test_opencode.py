import contextlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import backup
import charts
import daily
import message_stats


class OpenCodeTests(unittest.TestCase):
    def test_live_wal_snapshot_and_history(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'opencode.db'
            with contextlib.closing(sqlite3.connect(source)) as db:
                db.executescript("""
                    PRAGMA journal_mode=WAL;
                    CREATE TABLE credential(secret);
                    INSERT INTO credential VALUES ('not-for-backup');
                    CREATE TABLE session_v2(id,parent_id);
                    INSERT INTO session_v2 VALUES ('main',NULL),('child','main');
                    CREATE TABLE session_message(id,session_id,type,time_created,data);
                    CREATE TABLE session_part(message_id,data);
                    INSERT INTO session_part VALUES ('a','reply');
                    CREATE TABLE automation(session_id,action);
                    INSERT INTO automation VALUES ('job','private');
                """)
                def insert(mid, sid, kind, **data):
                    db.execute('INSERT INTO session_message VALUES (?,?,?,1767225600000,?)',
                               (mid, sid, kind, json.dumps(data)))

                def save(name, app):
                    db.commit()
                    snap = root / 'backups' / name
                    path = snap / source.name
                    backup.copy_file(source, path)
                    manifest = dict(files=[dict(path=path.name, source=str(source), app=app,
                                                sha256=backup.digest(path))])
                    (snap / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
                    return snap, manifest

                for sid in ['main', 'child', 'job']:
                    insert('u'+sid, sid, 'user', text='expanded', metadata=dict(displayText='Hi 你'))
                insert('a', 'main', 'assistant', model=dict(id='deepseek-v4.1-flash-fast'),
                       tokens=dict(input=1, output=2, reasoning=7, cache=dict(read=3, write=4)))
                save('old', 'other-agent')
                db.execute("DELETE FROM session_message WHERE id='a'")
                insert('b', 'main', 'compaction', tokens=dict(input=5, output=1))
                snap, manifest = save('new', 'opencode')
            with contextlib.closing(sqlite3.connect(snap / source.name)) as saved:
                names = {r[0] for r in saved.execute('SELECT name FROM sqlite_master')}
                self.assertFalse(names.intersection({'credential','automation'}))
                self.assertEqual(saved.execute('SELECT data FROM session_part').fetchone(), ('reply',))
            events, errors, *_ = daily.collect_history(root, snap, manifest, backup.records)
            self.assertFalse(errors)
            self.assertEqual(len(events), 2)
            self.assertEqual(daily.aggregate(events)[0]['total_tokens'], 23)
            self.assertEqual({charts.model_tier(e['model']) for e in events.values()},
                             {'DeepSeek Flash', 'unknown'})
            msgs, errors, *_ = message_stats.collect_history(root, snap, manifest, backup.records)
            self.assertFalse(errors)
            self.assertEqual(len(msgs), 3)
            self.assertEqual(message_stats.summarize(msgs)['estimated']['characters'], 3)
            self.assertEqual(message_stats.summarize(msgs)['conservative']['messages'], 0)
