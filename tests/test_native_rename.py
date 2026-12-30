import json
from test_hub import Fixture,SID

class NativeRenameIntegrationTests(Fixture):
    def test_native_rename_updates_without_touching_conversation(self):
        self.make_session()
        self.grant()
        index=self.root/'session_index.jsonl'
        index.write_text(json.dumps({'id':SID,'thread_name':'原生名称一'})+'\n',encoding='utf-8')
        first=self.hub.history.sessions('codex')['items'][0]
        self.assertEqual(first['title'],'原生名称一')
        index.write_text(json.dumps({'id':SID,'thread_name':'原生名称二'})+'\n',encoding='utf-8')
        second=self.hub.history.sessions('codex')['items'][0]
        self.assertEqual(second['title'],'原生名称二')
