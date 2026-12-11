import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import backup
import daily
import portable


class PortableBackupTests(unittest.TestCase):
    def test_migrate_increment_restore_and_reject_corruption(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory(dir=os.getenv('BACKUP_TEST_VOLUME')) as external, patch.object(portable, 'CHUNK_SIZE', 64):
            root = Path(directory)
            archive = portable.Archive.initialize(Path(external) / 'usb')
            identity = daily.local_device(root)['device_id']
            device = archive.device(identity)
            source = root / 'session.jsonl'
            row = json.dumps({'timestamp': '2026-12-10T08:00:00Z', 'message': {'id': 'one', 'usage': {'input_tokens': 3, 'output_tokens': 7}}}) + '\n'
            source.write_text(row, encoding='utf-8')
            with patch.object(backup, 'ROOT', root), patch.object(backup, 'HOME', root), patch.object(backup, 'discover', return_value=([('claude', source)], [])):
                backup.backup()
                self.assertEqual(portable.migrate(archive, device, root, daily.collect_history, backup.records), source.stat().st_size)
                self.assertEqual(portable.migrate(archive, device, root, daily.collect_history, backup.records), 0)
                portable.configure(root, archive, identity)
                self.assertEqual(portable.Archive.configured(root)[1], device)
                with source.open('a', encoding='utf-8') as stream:
                    stream.write(row.replace('one', 'two'))
                snapshot, manifest = backup.portable_backup(archive, device)
                self.assertLess(manifest['incremental']['new_bytes'], source.stat().st_size)
                self.assertEqual(backup.usage_report(snapshot, manifest, archive, device)['observed_total_tokens'], 20)
                archive.restore(manifest, root / 'restore')
                self.assertEqual((root / 'restore/files/session.jsonl').read_bytes(), source.read_bytes())
                archive.chunk(manifest['files'][0]['chunks'][0]).write_bytes(b'corrupt')
                with self.assertRaisesRegex(RuntimeError, 'Damaged chunk'):
                    backup.portable_backup(archive, device)
                self.assertEqual(portable.latest(device)[0], snapshot)
                archive.location.rename(Path(external) / 'unmounted')
                with self.assertRaisesRegex(RuntimeError, '请插上备份 U 盘'):
                    portable.Archive.configured(root)
