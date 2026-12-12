import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import backup
import message_stats as m


def codex(text, kinds=None):
    return {'type':'response_item', 'timestamp':'2026-12-01T00:00:00Z', 'payload':{'type':'message', 'role':'user',
        'content':[{'type':'input_text','text': text}], 'internal_chat_message_metadata_passthrough':{'turn_id':'a','create_time':1,'content_item_kinds':kinds or ['user.text']}}}


class MessageStatsTests(unittest.TestCase):
    def test_separate_human_automated_and_uncertain(self):
        row=codex('你好，AI')
        self.assertEqual(m.classify(row,'codex','s','user')[0], 'human')
        self.assertEqual(m.classify(row,'codex','s','automation')[0], 'automated')
        self.assertEqual(m.classify(row,'codex','s','subagent')[0], 'automated')
        self.assertEqual(m.classify(codex('rules',['agents_md.instructions']),'codex','s','user'), None)
        self.assertIsNone(m.classify({'type':'user','message':{'content':[{'type':'tool_result','content':'foo'}]}},'claude','s',None))
        self.assertEqual(m.classify({'type':'user','origin':{'kind':'peer'},'message':{'content':'hello'}},'claude','s',None)[0], 'automated')
        self.assertEqual(m.classify({'type':'user','origin':{'kind':'human'},'message':{'content':'hello'}},'claude','s',None)[0], 'human')
        self.assertEqual(m.classify({'type':'user','message':{'content':'hello'}},'claude','s',None)[0], 'uncertain')
        self.assertEqual(m.classify({'type':'USER_INPUT','source':'USER_EXPLICIT','content':'hello','step_index':1},'antigravity','s',None)[0], 'uncertain')
        self.assertEqual(m.classify({'type':'message','role':'user','content':[{'type':'input_text','text':'hello'}],'providerData':{'isMeta':True}},'workbuddy','s',None)[0], 'automated')

    def test_snapshot_dedup_and_no_text_in_report(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); snap=root/'backups/new';snap.mkdir(parents=True)
            path=snap/'rollout-one.jsonl'
            meta={'type':'session_meta','payload':{'id':'session','thread_source':'user'}}
            path.write_text('\n'.join(json.dumps(x,ensure_ascii=False) for x in (meta,codex('私密消息'),codex('私密消息')))+'\n',encoding='utf-8')
            manifest={'files':[{'app':'codex','source':'/sessions/rollout-one.jsonl','path':path.name,'sha256':'hash'}]}
            result=m.write_report(root,snap,manifest,backup.records,root/'report')
            self.assertEqual(result['totals'][0]['messages'],1)
            self.assertEqual(result['totals'][0]['characters'],4)
            self.assertNotIn('私密消息',(root/'report/message-statistics.json').read_text(encoding='utf-8'))

if __name__=='__main__': unittest.main()
