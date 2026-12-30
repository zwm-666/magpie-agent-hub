import hashlib
import json
import os
import sqlite3
import unittest

from hub import remote_worker
from hub.agents import Agent, public_events
from hub.settings import HubError
from test_hub import Fixture


class HermesTests(Fixture):
    def make_db(self):
        root = self.root / "hermes"
        root.mkdir()
        path = root / "state.db"
        db = sqlite3.connect(str(path))
        db.executescript("""
        CREATE TABLE sessions(id TEXT PRIMARY KEY,title TEXT,cwd TEXT,started_at REAL,last_activity_at REAL,hidden INTEGER DEFAULT 0);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT,timestamp REAL,active INTEGER,display_order INTEGER,reasoning_content TEXT);
        INSERT INTO sessions VALUES('session-1','合成Hermes','/synthetic',1,2,0);
        INSERT INTO sessions VALUES('hidden','隐藏','/synthetic',1,3,1);
        INSERT INTO messages VALUES(1,'session-1','user','你好',1,1,1,'PRIVATE');
        INSERT INTO messages VALUES(2,'session-1','assistant','公开回复',2,1,2,'PRIVATE');
        INSERT INTO messages VALUES(3,'session-1','tool','PRIVATE_TOOL',3,1,3,NULL);
        INSERT INTO messages VALUES(4,'session-1','assistant','INACTIVE',4,0,4,NULL);
        ALTER TABLE sessions ADD COLUMN source TEXT DEFAULT 'cli';
        ALTER TABLE sessions ADD COLUMN archived INTEGER DEFAULT 0;
        ALTER TABLE sessions ADD COLUMN model_config TEXT;
        ALTER TABLE messages ADD COLUMN compacted INTEGER DEFAULT 0;
        ALTER TABLE messages ADD COLUMN display_kind TEXT;
        ALTER TABLE messages ADD COLUMN display_metadata TEXT;
        ALTER TABLE messages ADD COLUMN display_identity BLOB;
        ALTER TABLE messages ADD COLUMN _compressed_summary INTEGER DEFAULT 0;
        """)
        db.commit()
        db.close()
        return path

    def test_readonly_sqlite_history_public_columns(self):
        path = self.make_db()
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        self.grant("hermes")
        sessions = self.hub.history.sessions("hermes")
        self.assertEqual(sessions["total"], 1)
        self.assertEqual(sessions["items"][0]["session_id"], "session-1")
        result = self.hub.history.read("hermes:session-1")
        self.assertEqual([x["text"] for x in result["items"]], ["你好", "公开回复"])
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_sqlite_pagination_and_parameterized_id(self):
        self.make_db()
        self.grant("hermes")
        result = self.hub.history.read("hermes:session-1", 1, 1)
        self.assertEqual(result["items"][0]["text"], "公开回复")
        with self.assertRaises(HubError):
            self.hub.history.read("hermes:session-1' OR 1=1 --")

    def test_blank_or_missing_native_title_keeps_the_complete_id(self):
        path = self.make_db()
        sid = "s" * 110
        db = sqlite3.connect(str(path))
        try:
            db.execute("UPDATE sessions SET title='   ' WHERE id='session-1'")
            db.execute("INSERT INTO sessions(id,started_at) VALUES(?,3)", (sid,))
            db.commit()
        finally:
            db.close()
        self.grant("hermes")
        results = [self.hub.history.sessions("hermes")]
        if os.name != "nt":
            results.append(remote_worker.handle({"op": "sessions", "agent": "hermes", "root": str(path.parent)}))
        for result in results:
            titles = {row["session_id"]: (row["title"], row["title_source"]) for row in result["items"]}
            self.assertEqual(titles, {sid: (sid, "session_id"), "session-1": ("session-1", "session_id")})

    def test_stream_json_public_events_and_failure(self):
        self.assertEqual(public_events("hermes", {"type": "tool_result", "output": "PRIVATE"}), [])
        events = public_events("hermes", {"type": "result", "session_id": "s", "exit_code": 1, "error": "failed", "text": "公开部分"})
        self.assertEqual([e["type"] for e in events], ["session", "message", "error"])
        self.assertTrue(events[1]["snapshot"])

    def test_cli_contract_requires_confirmed_flags(self):
        agent = Agent("hermes", ["/usr/local/bin/hermes"], "--query-file --format stream-json --resume --no-restore-cwd")
        self.assertTrue(agent.capabilities()["send"])
        self.assertEqual(agent.argv("20261229_session-1")[-3:], ["--resume", "20261229_session-1", "--no-restore-cwd"])
        with self.assertRaises(HubError):
            agent.argv("--provider")

    def test_hidden_internal_and_archived_sessions_cannot_be_read_by_id(self):
        path = self.make_db()
        db = sqlite3.connect(str(path))
        db.execute("INSERT INTO sessions(id,started_at,source) VALUES('internal',1,'tool')")
        db.execute("INSERT INTO sessions(id,started_at,archived) VALUES('archived',1,1)")
        db.execute("INSERT INTO sessions(id,started_at,source) VALUES('subagent',1,'subagent')")
        db.execute("INSERT INTO sessions(id,started_at,model_config) VALUES('delegate',1,?)", ('{"_delegate_from":"parent"}',))
        db.commit()
        db.close()
        self.grant("hermes")
        self.assertEqual(self.hub.history.sessions("hermes")["total"], 1)
        for sid in ("hidden", "internal", "archived", "subagent", "delegate"):
            with self.assertRaises(HubError):
                self.hub.history.read("hermes:" + sid)

    def test_display_projection_skips_hidden_model_only_and_summary_rows(self):
        path = self.make_db()
        db = sqlite3.connect(str(path))
        db.execute("INSERT INTO messages(id,session_id,role,content,timestamp,active,display_kind) VALUES(5,'session-1','assistant','HIDDEN',5,1,'hidden')")
        db.execute("INSERT INTO messages(id,session_id,role,content,timestamp,active,display_metadata) VALUES(6,'session-1','assistant','MODEL_ONLY',6,1,?)", ('{"model_only":true}',))
        db.execute("INSERT INTO messages(id,session_id,role,content,timestamp,active,_compressed_summary) VALUES(7,'session-1','user','SUMMARY',7,1,1)")
        db.execute("INSERT INTO messages(id,session_id,role,content,timestamp,active,compacted,display_order,display_identity) VALUES(8,'session-1','assistant','压缩前公开消息',8,0,1,8,X'AA')")
        db.execute("INSERT INTO messages(id,session_id,role,content,timestamp,active,compacted,display_order,display_identity) VALUES(9,'session-1','assistant','压缩前公开消息',8,1,0,8,X'AA')")
        db.commit()
        db.close()
        self.grant("hermes")
        result = self.hub.history.read("hermes:session-1")
        self.assertEqual([m["text"] for m in result["items"]], ["你好", "公开回复", "压缩前公开消息"])
        self.assertFalse(result["lineage_complete"])


if __name__ == "__main__":
    unittest.main()
