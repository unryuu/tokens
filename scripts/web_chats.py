"""Convert local Claude and ChatGPT conversations.json exports to text records."""
import argparse
import hashlib
import json
from pathlib import Path
import textwrap

ROOT = Path(__file__).resolve().parents[1]


def text_of(message):
    content = message.get('content') or []
    parts = content.get('parts', []) if isinstance(content, dict) else content
    texts = []
    for part in parts:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict) and part.get('type') == 'text':
            texts.append(part.get('text', ''))
    return '\n'.join(texts) or message.get('text') or ''


def records(chat):
    if isinstance(chat.get('chat_messages'), list):
        provider = 'claude'
        rows = ((m.get('uuid'), m.get('parent_message_uuid'), m)
                for m in chat['chat_messages'])
    elif isinstance(chat.get('mapping'), dict):
        provider = 'chatgpt'
        rows = ((key, node.get('parent'), node.get('message'))
                for key, node in chat['mapping'].items())
    else:
        raise ValueError('Expected Claude chat_messages or ChatGPT mapping')
    session = chat.get('uuid') or chat.get('conversation_id') or chat.get('id')
    if not session:
        raise ValueError('Missing conversation ID')
    for key, parent, message in rows:
        if not message:
            continue
        role = message.get('sender') or (message.get('author') or {}).get('role')
        if role not in ('human', 'user', 'assistant'):
            continue
        if (message.get('metadata') or {}).get('is_visually_hidden_from_conversation'):
            continue
        text = text_of(message)
        if not text.strip():
            continue
        if not key:
            raise ValueError('Missing message ID')
        yield dict(provider=provider, conversation_id=session, message_id=key,
                   parent_id=parent, title=chat.get('name') or chat.get('title') or '',
                   role='user' if role == 'human' else role,
                   timestamp=message.get('created_at', message.get('create_time')), text=text)


def convert(paths, dest):
    dest.mkdir(parents=True, exist_ok=False)
    seen = {}
    sessions = {}
    duplicates = revisions = 0
    with (dest / 'messages.jsonl').open('x', encoding='utf8') as out:
        for path in paths:
            chats = json.loads(path.read_text(encoding='utf-8-sig'))
            for chat in chats if isinstance(chats, list) else [chats]:
                for row in records(chat):
                    group = (row['provider'], row['conversation_id'])
                    key = group + (row['message_id'],)
                    versions = seen.setdefault(key, set())
                    version = hashlib.sha256(row['text'].encode()).hexdigest()
                    if version in versions:
                        duplicates += 1
                        continue
                    revisions += int(bool(versions))
                    versions.add(version)
                    row['revision'] = len(versions)
                    out.write(json.dumps(row, ensure_ascii=False) + '\n')
                    if group not in sessions:
                        sessions[group] = dest / f"{len(sessions)+1:05d}-{group[0]}.md"
                    with sessions[group].open('a', encoding='utf8') as md:
                        if md.tell() == 0:
                            md.write('# ' + row['provider'] + '\n\n')
                            md.write(textwrap.indent(row['title'], '    ') + '\n\n')
                        md.write(f"## {row['role']} · {row['revision']}\n\n")
                        info = {k: row[k] for k in ('timestamp', 'message_id', 'parent_id')}
                        md.write('    ' + json.dumps(info) + '\n\n')
                        md.write(textwrap.indent(row['text'], '    ') + '\n\n')
    result = dict(conversations=len(sessions), message_ids=len(seen),
                  additional_versions=revisions, duplicates=duplicates)
    (dest / 'summary.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='+', type=Path)
    parser.add_argument('--dest', type=Path, default=ROOT / 'reports/web-chats')
    opts = parser.parse_args()
    print(convert(opts.paths, opts.dest))
