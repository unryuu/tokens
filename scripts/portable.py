"""Portable snapshots backed by immutable, content-addressed chunks."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import tempfile
import uuid

CHUNK_SIZE = 16 * 1024 * 1024


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def atomic_write(path, content):
    temporary = path.with_name('.pending-' + uuid.uuid4().hex)
    with temporary.open('xb') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def save(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))


def relative(value):
    normalized = value.replace('\\', '/')
    path = PurePosixPath(normalized)
    if not path.parts or path.is_absolute() or '..' in path.parts or PureWindowsPath(value).drive:
        raise ValueError(f'Invalid archive path: {value}')
    return path.as_posix()


class Archive:
    def __init__(self, location):
        self.location = Path(location)
        self.marker = self.location / 'archive.json'
        marker = load(self.marker)
        if marker['version'] != 1:
            raise ValueError('Unsupported portable archive version')
        self.identity = str(uuid.UUID(marker['id']))

    @classmethod
    def initialize(cls, location):
        location = Path(location).resolve()
        location.mkdir(exist_ok=True)  # Never create a missing mount or parent.
        marker = location / 'archive.json'
        if not marker.exists():
            if any(location.iterdir()):
                raise ValueError('Choose an empty folder for the portable archive')
            save(marker, {'version': 1, 'id': str(uuid.uuid4())})
        return cls(location)

    @classmethod
    def configured(cls, root):
        config = root / '.local/portable-backup.json'
        if not config.exists():
            return None, None
        settings = load(config)
        try:
            archive = cls(settings['path'])
        except FileNotFoundError as error:
            raise RuntimeError(f'请插上备份 U 盘。找不到 {settings["path"]}') from error
        if archive.identity != settings['id']:
            raise RuntimeError('这不是已配置的备份 U 盘。')
        return archive, archive.device(settings['device'])

    def device(self, identity):
        return self.location / 'devices' / str(uuid.UUID(identity))

    def chunk(self, digest):
        if len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('Invalid chunk checksum')
        return self.location / 'chunks' / digest[:2] / digest

    def store(self, source, expected=None):
        if not self.marker.is_file():
            raise RuntimeError('备份 U 盘已断开。')
        full = hashlib.sha256()
        chunks, size, added = [], 0, 0
        with source.open('rb') as stream:
            initial = os.fstat(stream.fileno())
            remaining = initial.st_size
            while remaining:
                data = stream.read(min(CHUNK_SIZE, remaining))
                if not data:
                    raise RuntimeError(f'File truncated during backup: {source}')
                remaining -= len(data)
                full.update(data)
                size += len(data)
                digest = hashlib.sha256(data).hexdigest()
                chunks.append(digest)
                target = self.chunk(digest)
                if not target.exists():
                    (self.location / 'chunks').mkdir(exist_ok=True)
                    target.parent.mkdir(exist_ok=True)
                    atomic_write(target, data)
                    added += len(data)
            final = os.fstat(stream.fileno())
        checksum = full.hexdigest()
        if expected and (checksum != expected['sha256'] or size != expected['bytes']):
            raise RuntimeError(f'Backup content changed: {source}')
        changed = (initial.st_size, initial.st_mtime_ns) != (final.st_size, final.st_mtime_ns)
        return {'bytes': size, 'sha256': checksum, 'chunks': chunks}, added, changed

    def blocks(self, entry):
        full = hashlib.sha256()
        size = 0
        for digest in entry['chunks']:
            data = self.chunk(digest).read_bytes()
            if len(data) > CHUNK_SIZE or hashlib.sha256(data).hexdigest() != digest:
                raise RuntimeError(f'Damaged chunk: {digest}')
            full.update(data)
            size += len(data)
            yield data
        if size != entry['bytes'] or full.hexdigest() != entry['sha256']:
            raise RuntimeError(f'Checksum mismatch: {entry["path"]}')

    def reconstruct(self, entry, stream=None):
        for data in self.blocks(entry):
            if stream is not None:
                stream.write(data)

    def open(self, entry):
        return io.BufferedReader(ChunkReader(self.blocks(entry)))

    def verify(self, manifests):
        checked = set()
        for manifest in manifests:
            for entry in manifest['files']:
                key = (entry['sha256'], entry['bytes'], tuple(entry['chunks']))
                if key not in checked:
                    self.reconstruct(entry)
                    checked.add(key)
        print(f'Verified {len(checked)} portable file checksums.', flush=True)

    @contextlib.contextmanager
    def materialize(self, snapshot, entry):
        if 'chunks' not in entry:
            yield snapshot / entry['path']
            return
        with tempfile.TemporaryDirectory(prefix='agent-backup-') as folder:
            target = Path(folder) / PurePosixPath(relative(entry['path'])).name
            with target.open('xb') as stream:
                self.reconstruct(entry, stream)
            yield target

    def restore(self, manifest, destination, selected=None):
        destination = destination.resolve()
        if destination.exists():
            raise FileExistsError(f'Choose a new restore directory: {destination}')
        entries = [e for e in manifest['files'] if selected is None or e['path'] == selected]
        if not entries:
            raise ValueError('No matching files in snapshot')
        destination.mkdir()
        for entry in entries:
            target = destination / relative(entry['path'])
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name('.pending-' + uuid.uuid4().hex)
            with temporary.open('xb') as stream:
                self.reconstruct(entry, stream)
            if target.exists():
                raise FileExistsError(target)
            temporary.rename(target)



class ChunkReader(io.RawIOBase):
    def __init__(self, blocks):
        super().__init__()
        self.blocks = blocks
        self.remaining = memoryview(b'')

    def readable(self):
        return True

    def readinto(self, buffer):
        if not self.remaining:
            self.remaining = memoryview(next(self.blocks, b''))
        count = min(len(buffer), len(self.remaining))
        buffer[:count] = self.remaining[:count]
        self.remaining = self.remaining[count:]
        return count


def snapshots(device):
    return sorted((device / 'backups').glob('*/manifest.json'))


def latest(device):
    base = device / 'backups'
    name = (base / 'LATEST').read_text(encoding='utf-8').strip()
    if relative(name) != name or '/' in name or name == '.':
        raise ValueError('Invalid latest snapshot name')
    snapshot = base / name
    return snapshot, load(snapshot / 'manifest.json')


def commit(device, name, manifest):
    path = device / 'backups' / name / 'manifest.json'
    base = device.parent.parent
    if not (base / 'archive.json').is_file():
        raise RuntimeError('备份 U 盘已断开。')
    for folder in (device.parent, device, device / 'backups', path.parent):
        folder.mkdir(exist_ok=True)
    if path.exists():
        if load(path) != manifest:
            raise RuntimeError(f'Snapshot already exists with different contents: {name}')
    else:
        save(path, manifest)
    return path.parent


def mark_latest(device, name):
    atomic_write(device / 'backups/LATEST', (name + '\n').encode('ascii'))


def migrate(archive, device, root, collect_history, read_records):
    original, original_manifest = latest(root)
    imports = []
    added = reused = 0
    for path in snapshots(root):
        manifest = load(path)
        if manifest['errors']:
            raise RuntimeError(f'Cannot migrate incomplete snapshot: {path.parent.name}')
        entries = []
        for entry in manifest['files']:
            stored, written, changed = archive.store(path.parent / entry['path'], expected=entry)
            if changed:
                raise RuntimeError(f'Backup changed during migration: {entry["path"]}')
            entries.append({**entry, **stored, 'path': relative(entry['path'])})
            added += written
            reused += stored['bytes'] - written
        imports.append((path.parent.name, {**manifest, 'files': entries}))
    for name, manifest in imports:
        commit(device, name, manifest)
    expected_names = {name for name, _ in imports}
    if {path.parent.name for path in snapshots(device)} != expected_names:
        raise RuntimeError('Destination already contains additional snapshots')
    archive.verify(manifest for _, manifest in imports)
    before, *_ = collect_history(root, original, original_manifest, read_records)
    current = device / 'backups' / original.name
    migrated = load(current / 'manifest.json')
    after, *_ = collect_history(device, current, migrated, read_records, archive.materialize, archive.open)
    if before != after:
        raise RuntimeError('Portable and local usage records differ')
    mark_latest(device, original.name)
    print(f'Migrated {len(imports)} snapshots and matched {len(after)} usage events. '
          f'New chunk bytes: {added:,}; reused bytes: {reused:,}.', flush=True)
    return added


def configure(root, archive, identity):
    settings = root / '.local/portable-backup.json'
    save(settings, {'path': str(archive.location), 'id': archive.identity, 'device': identity})
