"""Publish one immutable portable snapshot. Reuse whole blocks and short tails."""
import hashlib
import io
import json
import re
import uuid
import zipfile

import portable
from remote_store import digest

PACK_SIZE = 32 * 1024**2
STAMP = re.compile(r'\d{8}-\d{6}-\d{6}')


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False).encode('utf8')


def validate_path(value):
    path = portable.relative(value)
    if not path.startswith('files/') or ':' in path or path != value:
        raise ValueError('Unsafe snapshot path')
    return path


def catalog(remote, name):
    if not re.fullmatch(r'snapshot-[0-9a-f]{64}\.json', name):
        raise ValueError('Invalid catalog name')
    data = json.loads(remote.get(name))
    if data['version'] != 1 or not STAMP.fullmatch(data['stamp']):
        raise ValueError('Unsupported snapshot')
    for key in ('device', 'archive'):
        if str(uuid.UUID(data[key])) != data[key]:
            raise ValueError('Invalid identity')
    if data['manifest']['errors']:
        raise ValueError('Incomplete snapshot')
    for entry in data['manifest']['files']:
        validate_path(entry['path'])
        for h in entry['chunks']:
            pack, size = data['blocks'][h]
            if not (re.fullmatch('[0-9a-f]{64}', h) and
                    re.fullmatch(r'pack-[0-9a-f]{64}\.zip', pack) and
                    0 < size <= portable.CHUNK_SIZE and pack in data['packs']):
                raise ValueError('Invalid block reference')
    return data


def catalogs(remote):
    for name in sorted(remote.index):
        if name.startswith('snapshot-'):
            yield name, catalog(remote, name)


def split(archive, entry, previous, sizes):
    # Match the previous chunk boundaries, including a partially filled last block.
    stream = archive.open(entry)
    with stream:
        for h in previous:
            data = stream.read(sizes[h])
            if digest(data) != h:
                if data:
                    yield data
                break
            yield data
        while True:
            data = stream.read(portable.CHUNK_SIZE)
            if not data:
                break
            yield data


def publish(remote, archive, device):
    snapshot, manifest = portable.latest(device)
    if not STAMP.fullmatch(snapshot.name) or manifest['errors']:
        raise ValueError('Incomplete or invalid local snapshot')
    history = [item for _, item in catalogs(remote)
               if item['archive'] == archive.identity and item['device'] == device.name]
    blocks, hashes, prior = {}, {}, {}
    for item in sorted(history, key=lambda x: x['stamp']):
        blocks.update(item['blocks'])
        hashes.update(item['packs'])
        for row in item['manifest']['files']:
            prior[row['path']] = row['chunks']
    # Missing remote packs must be rebuilt from local data.
    sizes = {h: info[1] for h, info in blocks.items()}
    blocks = {h: info for h, info in blocks.items() if info[0] in remote.index}
    pending = {}
    used = set()

    def flush():
        if not pending:
            return
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as z:
            for h, data in pending.items():
                z.writestr(zipfile.ZipInfo(h), data, compress_type=zipfile.ZIP_DEFLATED)
        raw = buffer.getvalue()
        name = remote.put('pack', raw)
        hashes[name] = hashlib.md5(raw).hexdigest()  # rclone transport metadata
        for h, data in pending.items():
            blocks[h] = [name, len(data)]
        pending.clear()

    for entry in manifest['files']:
        key = validate_path(entry['path'])
        chunks = []
        for data in split(archive, entry, prior.get(key, []), sizes):
            h = digest(data)
            chunks.append(h)
            used.add(h)
            if h not in blocks:
                pending[h] = data
                if sum(map(len, pending.values())) >= PACK_SIZE:
                    flush()
        entry['chunks'] = chunks
    flush()
    selected = {h: blocks[h] for h in used}
    packs = {name: hashes[name] for name, size in selected.values()}
    for name, md5 in packs.items():
        remote.verify(name, md5)
    result = dict(version=1, device=device.name, archive=archive.identity, stamp=snapshot.name,
                  blocks=selected, packs=packs, manifest=manifest)
    return remote.put('snapshot', encode(result))


def restore(remote, name, dest, files=None):
    data = catalog(remote, name)
    if dest.exists() or (files is not None and files.exists()):
        raise FileExistsError('Use new directories for restore')
    dest.mkdir()
    portable.save(dest / 'archive.json', dict(version=1, id=data['archive']))
    archive = portable.Archive(dest)
    device = archive.device(data['device'])
    groups = {}
    for entry in data['manifest']['files']:
        for h in entry['chunks']:
            pack, size = data['blocks'][h]
            groups.setdefault(pack, {})[h] = size
    for pack, required in groups.items():
        with zipfile.ZipFile(io.BytesIO(remote.get(pack))) as z:
            for h, size in required.items():
                if z.getinfo(h).file_size != size:
                    raise ValueError('Invalid block size')
                content = z.read(h)
                if digest(content) != h:
                    raise ValueError('Invalid block checksum')
                path = archive.chunk(h)
                path.parent.mkdir(parents=True, exist_ok=True)
                portable.atomic_write(path, content)
    manifest = data['manifest']
    archive.verify([manifest])
    portable.commit(device, data['stamp'], manifest)
    portable.mark_latest(device, data['stamp'])
    if files:
        archive.restore(manifest, files)
