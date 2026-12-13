import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import backup
import message_stats as m


class MessageMergeTests(unittest.TestCase):
    def test_device_union_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root/'reports/sample'
            event = dict(app='codex', date='2026-01-01', category='likely', characters=7, han=3)
            source = report/'message-events.json'
            m.write_json(source, dict(version=1, events={'a'*64:event}))
            m.export(root, report)
            m.export(root, report)
            remote = root/'statistics/devices/other/message-events.json'
            m.write_json(remote, dict(version=1, events={
                'a'*64:dict(event,category='human'), 'b'*64:event,
                'c'*64:dict(event,category='automated')}))
            result = m.merge(root)
            self.assertEqual((result['devices'], result['duplicates']), (2,1))
            self.assertEqual(result['conservative'], dict(messages=1,characters=7,han=3))
            self.assertEqual(result['estimated'], dict(messages=2,characters=14,han=6))
            m.write_json(source, dict(version=1, events={'a'*64:dict(event,text='secret')}))
            with self.assertRaises(ValueError):
                m.export(root,report)

    def test_clean_full_and_classify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            snap = root/'backups/test'
            snap.mkdir(parents=True)
            files = []
            def add(name, app, rows):
                (snap/name).write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
                files.append(dict(app=app,path=name,source='/antigravity/brain/00000000-0000-0000-0000-000000000000/.system_generated/logs/'+name))
            human = '帮我看看这个问题？'
            def msg(i,t):
                return dict(type='response_item', timestamp=i, payload=dict(type='message',role='user',
                    content=[dict(type='input_text',text=t)],
                    internal_chat_message_metadata_passthrough=dict(content_item_kinds=['user.text'])))
            for origin,text in [('user',human),('automation','定时任务执行写入日报')]:
                add('rollout-'+origin+'.jsonl','codex',[
                    dict(type='session_meta',payload=dict(thread_source=origin,id=origin)),
                    *[msg(i,text+'<in-app-browser-context>secret</in-app-browser-context>') for i in range(30)]])
            row = dict(type='USER_INPUT',source='USER_EXPLICIT',step_index=0)
            add('transcript.jsonl','antigravity',[dict(row,content='<USER_REQUEST>帮',truncated_fields=['content'])])
            add('transcript_full.jsonl','antigravity',[dict(row,content='<USER_REQUEST>'+human+'</USER_REQUEST><ADDITIONAL_METADATA>secret</ADDITIONAL_METADATA>')])
            folder = root/'reports/test'
            result = m.write_report(root,snap,dict(files=files),backup.records,folder)
            self.assertEqual(result['local']['conservative']['characters'],30*len(human))
            self.assertEqual(result['local']['estimated']['characters'],31*len(human))
            for path in folder.iterdir():
                data = path.read_text(encoding='utf-8')
                self.assertNotIn('secret',data)
                self.assertNotIn(human,data)
