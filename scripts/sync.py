"""Explicit private replication. Normal backup.py commands never invoke this module."""
import argparse
import io
import json
from pathlib import Path
import tempfile
import uuid
import zipfile

import cloud_archive as cloud
import daily
import message_stats as messages
import portable
from remote_store import Remote

ROOT = Path(__file__).resolve().parents[1]


def local_ledgers(root):
    _, device = portable.Archive.configured(root)
    snapshot, manifest = portable.latest(device or root)
    report = root / 'reports' / snapshot.name
    usage = portable.load(report / 'usage.json')
    counts = portable.load(report / 'message-statistics.json')
    if (manifest['errors'] or usage['malformed_jsonl_lines'] or counts['read_errors']
            or counts['snapshot'] != snapshot.name or usage['snapshot'] != snapshot.name):
        raise ValueError('Incomplete report. Check the snapshot and rerun backup.py --report')
    events = daily.load_events([root / '.local/events.csv'])
    prompts = messages.read_ledger(report / 'message-events.json')
    if (sum(e['total_tokens'] for e in events.values()) != usage['observed_total_tokens']
            or len(events) != usage['coverage'].get('unique_usage_events', 0)
            or messages.summarize(prompts) != counts['local']):
        raise ValueError('Ledger mismatch. Rerun backup.py --report')
    if not cloud.STAMP.fullmatch(snapshot.name):
        raise ValueError('Unexpected snapshot name')
    identity = str(uuid.UUID(daily.local_device(root)['device_id']))
    return dict(device=identity, snapshot=snapshot.name, rules=daily.RULES_VERSION,
                version=1), events, prompts


def publish_stats(remote, root):
    meta, events, prompts = local_ledgers(root)
    # Serialize validated fields only. Never include free-form reports or source paths.
    with tempfile.TemporaryDirectory() as tmp:
        csv = Path(tmp) / 'events.csv'
        daily.write_csv(csv, daily.EVENT_FIELDS,
                        ({k: e[k] for k in daily.EVENT_FIELDS} for e in events.values()))
        parts = {'meta.json': cloud.encode(meta), 'events.csv': csv.read_bytes(),
                 'messages.json': cloud.encode(dict(version=1, events=prompts))}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for key, data in parts.items():
            z.writestr(zipfile.ZipInfo(key), data, compress_type=zipfile.ZIP_DEFLATED)
    return remote.put('ledger', buf.getvalue())


def read_stats(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z, tempfile.TemporaryDirectory() as folder:
        if sorted(z.namelist()) != ['events.csv', 'messages.json', 'meta.json']:
            raise ValueError('Unexpected ledger contents')
        meta = json.loads(z.read('meta.json'))
        if (meta['version'] != 1 or meta['rules'] != daily.RULES_VERSION
                or not cloud.STAMP.fullmatch(meta['snapshot'])):
            raise ValueError('Incompatible ledger')
        uuid.UUID(meta['device'])
        events, prompts = Path(folder) / 'events.csv', Path(folder) / 'messages.json'
        events.write_bytes(z.read('events.csv'))
        prompts.write_bytes(z.read('messages.json'))
        return meta, daily.load_events([events]), messages.read_ledger(prompts)


def pull(remote, root, include_local=False):
    # Full ledgers already contain history. Latest per device allows corrected counts.
    selected = {}
    for name in sorted(remote.index):
        if name.startswith('ledger-'):
            bundle = read_stats(remote.get(name))
            meta = bundle[0]
            key = meta['device']
            if key in selected and selected[key][0]['snapshot'] == meta['snapshot']:
                if selected[key] != bundle:
                    raise ValueError('Conflicting versions for the same snapshot')
            if key not in selected or selected[key][0]['snapshot'] < meta['snapshot']:
                selected[key] = bundle
    if not selected:
        raise ValueError('No statistics found in remote directory')
    if include_local:
        bundle = local_ledgers(root)
        key = bundle[0]['device']
        if key in selected and selected[key][0]['snapshot'] > bundle[0]['snapshot']:
            raise ValueError('Local snapshot is older than its remote copy')
        selected[key] = bundle
    events, prompts = {}, {}
    for meta, calls, rows in selected.values():
        for key, event in calls.items():
            events[key] = daily.combine(events.get(key), event)
        messages.combine(prompts, rows)
    dest = root / 'reports' / 'synced'
    dest.mkdir(parents=True, exist_ok=True)
    # Isolate the input from other statistics previously published in this checkout.
    with tempfile.TemporaryDirectory() as tmp:
        summary = daily.merge(Path(tmp), extra_events=events, output_root=dest)
    summary['devices'] = len(selected)
    portable.save(dest / 'statistics/summary.json', summary)
    portable.save(dest / 'sources.json', [v[0] for v in selected.values()])
    portable.save(dest / 'messages.json', messages.summarize(prompts))
    daily.write_csv(dest / 'events.csv', daily.EVENT_FIELDS, events.values())
    messages.write_json(dest / 'message-events.json', dict(version=1, events=prompts))
    print(dest, len(selected), 'devices,', len(events), 'calls,', len(prompts), 'message events')
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--remote', required=True, help='Dedicated rclone directory')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('push-stats', help='Upload only validated usage and message ledgers')
    commands.add_parser('pull').add_argument('--include-local', action='store_true')
    commands.add_parser('push-raw', help='Upload full portable snapshot including databases'
                        ).add_argument('--include-private-data', action='store_true', required=True)
    commands.add_parser('list')
    restore = commands.add_parser('restore')
    restore.add_argument('catalog')
    restore.add_argument('--dest', type=Path, required=True)
    restore.add_argument('--files', type=Path)
    args = parser.parse_args()
    remote = Remote(args.remote)
    if args.action == 'push-stats':
        print(publish_stats(remote, ROOT))
    elif args.action == 'pull':
        pull(remote, ROOT, args.include_local)
    elif args.action == 'push-raw':
        archive, device = portable.Archive.configured(ROOT)
        if not archive:
            parser.error('Run backup.py --init-portable first')
        print(cloud.publish(remote, archive, device))
    elif args.action == 'restore':
        cloud.restore(remote, args.catalog, args.dest, args.files)
    else:
        for name, data in cloud.catalogs(remote):
            for pack, md5 in data['packs'].items():
                remote.verify(pack, md5)
            print(data['device'], data['stamp'], name)
        for name in sorted(remote.index):
            if name.startswith('ledger-'):
                meta = read_stats(remote.get(name))[0]
                print(meta['device'], meta['snapshot'], name)


if __name__ == '__main__':
    main()
