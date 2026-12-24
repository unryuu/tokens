"""Immutable SHA-256 addressed objects in one private rclone directory."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

NAME = re.compile(r'(pack|snapshot|ledger)-([0-9a-f]{64})\.(zip|json)')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(name, data):
    match = NAME.fullmatch(name)
    if not match or digest(data) != match[2]:
        raise ValueError('Invalid object name or checksum: ' + name)
    return data


class Remote:
    def __init__(self, target):
        if (not re.fullmatch(r'[\w-]+:[^\r\n]+', target) or target.startswith('-')
                or not target.split(':', 1)[1].strip('/ ')):
            raise ValueError('Specify a private rclone directory, e.g. drive:tokens-private')
        self.target = target.rstrip('/') + '/'
        self.index = {}
        rows = json.loads(self.run('lsjson', self.target, '--files-only', '--hash',
                                   '--hash-type', 'md5'))
        for row in rows:
            name = row['Name']
            if NAME.fullmatch(name):
                if name in self.index:
                    raise ValueError('Duplicate remote name: ' + name)
                self.index[name] = row

    @staticmethod
    def run(*args):
        return subprocess.run(['rclone', *args, '--retries', '3', '--contimeout', '15s',
                               '--timeout', '2m'], stdout=subprocess.PIPE, check=True).stdout

    def get(self, name):
        if not NAME.fullmatch(name):
            raise ValueError('Invalid object name')
        return checked(name, self.run('cat', self.target + name))

    def put(self, kind, data):
        name = kind + '-' + digest(data) + ('.json' if kind == 'snapshot' else '.zip')
        checked(name, data)
        if name in self.index:
            self.verify(name)
            return name
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / name
            path.write_bytes(data)
            self.run('copyto', str(path), self.target + name, '--immutable', '--checksum')
        self.get(name)
        self.index[name] = {}
        print('Verified', name, len(data))
        return name

    def verify(self, name, md5=None):
        if name not in self.index:
            raise ValueError('Missing remote object: ' + name)
        actual = (self.index[name].get('Hashes') or {}).get('md5')
        if not md5 or not actual:
            self.get(name)
        elif actual != md5:
            raise ValueError('Remote checksum mismatch: ' + name)
