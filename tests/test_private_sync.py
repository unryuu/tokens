import io
import json
import os
import shutil
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import backup
import cloud_archive as cloud
import daily
import portable
from remote_store import Remote
import sync
import web_chats


class FakeDrive(Remote):
    """Simulate rclone storage, including readback and retries, without networking."""
    def __init__(self):
        self.files = {}
        self.writes = []
        super().__init__('test:private')

    def run(self, action, source, *args):
        if action == 'lsjson':
            return b'[]'
        if action == 'cat':
            return self.files[source]
        if action != 'copyto' or '--immutable' not in args or args[0] in self.files:
            raise AssertionError(args)
        self.files[args[0]] = Path(source).read_bytes()
        self.writes.append(args[0])


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.drive = FakeDrive()
        self.archive = portable.Archive.initialize(self.root / 'usb')
        self.device = self.archive.device(daily.local_device(self.root)['device_id'])

    def store(self, number, content):
        stamp = '20260101-000000-%06d' % number
        path = self.root / 'log'
        path.write_bytes(content)
        stored, *_ = self.archive.store(path)
        entry = dict(path='files/log', **stored)
        portable.commit(self.device, stamp, dict(files=[entry], errors=[]))
        portable.mark_latest(self.device, stamp)
        return cloud.publish(self.drive, self.archive, self.device)

    def test_append_rewrite_and_restore_old(self):
        with patch.object(portable, 'CHUNK_SIZE', 8):
            first = self.store(1, b'abcdefgh123')
            second = self.store(2, b'abcdefgh123456')
            data = cloud.catalog(self.drive, second)
            self.assertEqual(sorted(v[1] for v in data['blocks'].values()), [3, 3, 8])
            self.assertEqual(len(data['packs']), 2)
            third = self.store(3, b'abcZefgh123456')
            count = len(self.drive.writes)
            self.assertEqual(cloud.publish(self.drive, self.archive, self.device), third)
            self.assertEqual(len(self.drive.writes), count)
            for i, (name, raw) in enumerate([(first, b'abcdefgh123'),
                                             (second, b'abcdefgh123456'),
                                             (third, b'abcZefgh123456')]):
                dest = self.root / str(i)
                files = self.root / ('out' + str(i))
                cloud.restore(self.drive, name, dest, files)
                self.assertEqual((files / 'files/log').read_bytes(), raw)
                with self.assertRaises(FileExistsError):
                    cloud.restore(self.drive, name, dest)

    def test_retry_and_corruption(self):
        put = self.drive.put

        def interrupt(kind, data):
            if kind == 'snapshot':
                raise OSError('offline')
            return put(kind, data)

        with patch.object(self.drive, 'put', interrupt), self.assertRaises(OSError):
            self.store(1, b'hello')
        name = cloud.publish(self.drive, self.archive, self.device)
        self.assertEqual(len(self.drive.writes), 2)
        self.drive.files[self.drive.writes[0]] = b'corrupt'
        with self.assertRaises(ValueError):
            cloud.restore(self.drive, name, self.root / 'broken')
        with self.assertRaises(ValueError):
            cloud.publish(self.drive, self.archive, self.device)

    def test_recover_missing_pack(self):
        name = self.store(1, b'important')
        pack = next(iter(cloud.catalog(self.drive, name)['packs']))
        del self.drive.files[self.drive.target + pack]
        del self.drive.index[pack]
        self.assertEqual(cloud.publish(self.drive, self.archive, self.device), name)
        cloud.restore(self.drive, name, self.root / 'recovered')

    def test_latest_version_per_device(self):
        name = self.report(self.root, ['one'])
        self.report(self.root, ['one', 'two'])
        result = sync.pull(self.drive, self.root)
        self.assertEqual((result['devices'], result['unique_calls']), (1, 2))
        self.drive.files[self.drive.target + name] = b'broken'
        with self.assertRaises(ValueError):
            sync.pull(self.drive, self.root)

    def test_unsafe_names(self):
        for name in ['../x', 'files/../x', 'files/x:y', 'files/../../x', '/files/x']:
            with self.assertRaises(ValueError):
                cloud.validate_path(name)

    @unittest.skipUnless(shutil.which('rclone'), 'optional rclone not installed')
    def test_rclone_local_backend(self):
        folder = self.root / 'remote'
        folder.mkdir()
        config = self.root / 'rclone.conf'
        config.touch()
        with patch.dict(os.environ, {'RCLONE_CONFIG': str(config),
                                     'RCLONE_CONFIG_TESTDRIVE_TYPE': 'local'}):
            target = 'testdrive:' + folder.as_posix()
            self.drive = Remote(target)
            name = self.store(1, b'example')
            self.report(self.root, ['one'])
            again = Remote(target)
            self.assertEqual(cloud.publish(again, self.archive, self.device), name)
            cloud.restore(again, name, self.root / 'new', self.root / 'files')
            self.assertEqual((self.root / 'files/files/log').read_bytes(), b'example')
            self.assertEqual(sync.pull(again, self.root)['unique_calls'], 1)

    def report(self, folder, ids):
        source = folder / 'session.jsonl'
        source.write_text(''.join(json.dumps({
            'timestamp': '2026-01-01T00:00:00Z', 'type': 'assistant',
            'message': {'id': key, 'usage': {'input_tokens': 3, 'output_tokens': 7}}
        }) + '\n' for key in ids) + json.dumps({
            'timestamp': '2026-01-01T00:01:00Z', 'type': 'user', 'uuid': 'shared',
            'message': {'role': 'user', 'content': 'PRIVATE_BODY'}}) + '\n', encoding='utf8')
        with patch.object(backup, 'ROOT', folder), patch.object(backup, 'HOME', folder), \
                patch.object(backup, 'discover', return_value=([('claude', source)], [])):
            snapshot, manifest = backup.backup()
            backup.usage_report(snapshot, manifest)
        return sync.publish_stats(self.drive, folder)

    def test_stats_privacy_and_union(self):
        self.report(self.root, ['one'])
        other = self.root / 'other'
        other.mkdir()
        name = self.report(other, ['one', 'two'])
        with zipfile.ZipFile(io.BytesIO(self.drive.get(name))) as z:
            self.assertEqual(set(z.namelist()), {'meta.json', 'events.csv', 'messages.json'})
            for item in z.namelist():
                self.assertNotIn(b'PRIVATE_BODY', z.read(item))
                self.assertNotIn(b'session.jsonl', z.read(item))
        for _ in range(2):
            result = sync.pull(self.drive, self.root, include_local=True)
            self.assertEqual((result['devices'], result['unique_calls'], result['total_tokens']),
                             (2, 2, 20))
        messages = portable.load(self.root / 'reports/synced/message-events.json')
        self.assertEqual(len(messages['events']), 1)
        (self.root / '.local/events.csv').write_text('invalid', encoding='utf8')
        with self.assertRaises(ValueError):
            sync.publish_stats(self.drive, self.root)

    def test_web_exports(self):
        msg = dict(uuid='x', sender='human', text='First')
        chat = dict(uuid='c', chat_messages=[msg, msg, dict(msg, text='Revision')])
        branch = dict(id='c', mapping={'x': dict(parent='root', message=dict(
            author=dict(role='user'), content=dict(parts=['Question']))),
            'y': dict(parent='x', message=dict(author=dict(role='assistant'),
                                               content=dict(parts=['Answer'])))})
        path = self.root / 'in.json'
        portable.save(path, [chat, branch])
        dest = self.root / 'converted'
        self.assertEqual(web_chats.convert([path], dest),
                         dict(conversations=2, message_ids=3, additional_versions=1, duplicates=1))
        rows = (dest / 'messages.jsonl').read_text(encoding='utf8').splitlines()
        self.assertEqual(json.loads(rows[-1])['parent_id'], 'x')
        with self.assertRaises(FileExistsError):
            web_chats.convert([path], dest)
