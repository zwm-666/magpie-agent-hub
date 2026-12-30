import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hub import remote_worker
from hub.runtimes import Runtime, discover_runtimes
import hub.runtimes as runtimes


class RuntimeShapeTests(unittest.TestCase):
    def test_wrap_wsl_cwd_before_exec(self):
        runtime = Runtime("wsl:Ubuntu", "Ubuntu", "wsl", ["wsl.exe", "--distribution", "Ubuntu"])
        self.assertEqual(runtime.wrap(["python3", "-c", "print(1)"], cwd="/work/tree"),
                         ["wsl.exe", "--distribution", "Ubuntu", "--cd", "/work/tree", "--exec",
                          "python3", "-c", "print(1)"])

    def test_wrap_docker_interactive_and_cwd(self):
        runtime = Runtime("docker:abc", "abc", "docker", ["docker.exe", "exec", "abc"])
        self.assertEqual(runtime.wrap(["sh", "-c", "echo $(touch pwned)"], interactive=True, cwd="/work"),
                         ["docker.exe", "exec", "-i", "--workdir", "/work", "abc", "sh", "-c",
                          "echo $(touch pwned)"])
        with self.assertRaises(ValueError):
            runtime.wrap(["echo", "ok"], cwd="relative")

    def test_discovery_filters_internal_wsl_and_sticks_to_context(self):
        def listed(command, args):
            if command == "wsl.exe":
                return ["Ubuntu", "docker-desktop", "docker-desktop-data"]
            return ["0123456789abcdef0123"]
        with patch.object(runtimes, "_command_path", side_effect=lambda *names: names[0]):
            with patch.object(runtimes, "_list_output", side_effect=listed):
                with patch.object(runtimes, "_docker_local_context", return_value="desktop"):
                    found = discover_runtimes()
        self.assertEqual([item.id for item in found], ["wsl:Ubuntu", "docker:0123456789abcdef0123"])
        self.assertEqual(found[1].prefix[:3], ["docker.exe", "--context", "desktop"])

    def test_probe_accepts_node_and_known_codex_js_without_python(self):
        output = ("__MAGPIE_HOME__/root\n"
                  "__MAGPIE_PYTHON__\n"
                  "__MAGPIE_NODE__/usr/local/bin/node\n"
                  "__MAGPIE_KNOWN_EXEC__codex=/opt/codex/bin/codex.js\n").encode()
        runtime = Runtime("docker:x", "x", "docker", ["docker", "exec", "x"])
        with patch.object(runtimes, "_run", return_value=(0, output, b"")):
            result = runtime.probe()
        self.assertEqual(result["python"], "")
        self.assertEqual(result["node"], "/usr/local/bin/node")
        self.assertEqual(result["executables"]["codex"], "/opt/codex/bin/codex.js")

    def test_request_keeps_payload_on_stdin(self):
        runtime = Runtime("docker:x", "x", "docker", ["docker", "exec", "x"])
        response = json.dumps({"items": [], "total": 0, "offset": 0, "limit": 10}).encode()
        calls = []
        with patch.object(runtime, "probe", return_value={"python": "/usr/bin/python3"}):
            with patch.object(runtimes, "_run", side_effect=lambda argv, **kwargs: calls.append((argv, kwargs)) or
                              (0, response, b"")):
                result = runtime.request({"op": "sessions", "agent": "codex", "root": "/root/sessions", "limit": 10})
        self.assertEqual(result["total"], 0)
        self.assertEqual(calls[0][0][0:3], ["docker", "exec", "-i"])
        self.assertNotIn("/root/sessions", calls[0][0])
        self.assertTrue(calls[0][0][-1].startswith("import base64,zlib;exec("))
        self.assertLess(len(calls[0][0][-1].encode("ascii")), 15 * 1024)
        self.assertIn(b'"root":"/root/sessions"', calls[0][1]["input_data"])


@unittest.skipUnless(os.name != "nt", "remote worker paths use the Linux runtime namespace")
class WorkerJsonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "sessions"
        self.root.mkdir()

    def write_jsonl(self, rows):
        path = self.root / "one.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\nnot json\n", encoding="utf-8")
        return path

    def test_codex_public_filter_corruption_and_pagination(self):
        sid = "s-1"
        self.write_jsonl([
            {"type": "session_meta", "payload": {"id": sid, "cwd": "/work"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": "hello"}]}},
            {"type": "response_item", "payload": {"type": "reasoning", "text": "PRIVATE"}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "summary",
             "content": [{"type": "output_text", "text": "PRIVATE"}]}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant",
             "content": [{"type": "output_text", "text": "public"}]}},
        ])
        listed = remote_worker.handle({"op": "sessions", "agent": "codex", "root": str(self.root), "limit": 10})
        self.assertEqual(listed["items"][0]["id"], "codex:s-1")
        read = remote_worker.handle({"op": "read", "agent": "codex", "root": str(self.root),
                                     "session_id": sid, "offset": 1, "limit": 1})
        self.assertEqual(read["total"], 2)
        self.assertEqual(read["items"][0]["text"], "public")
        self.assertNotIn("PRIVATE", json.dumps(read))

    def test_path_and_symlink_restrictions(self):
        outside = Path(self.temp.name) / "outside.jsonl"
        outside.write_text('{"type":"session_meta","payload":{"id":"outside"}}\n', encoding="utf-8")
        link = self.root / "link.jsonl"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("symlink unavailable")
        self.assertEqual(remote_worker.handle({"op": "sessions", "agent": "codex", "root": str(self.root)})["total"], 0)
        with self.assertRaises(ValueError):
            remote_worker.handle({"op": "workspace", "path": str(self.root / "missing")})


@unittest.skipUnless(os.name != "nt", "remote worker paths use the Linux runtime namespace")
class WorkerHermesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        db = sqlite3.connect(str(self.root / "state.db"))
        db.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, cwd TEXT, started_at TEXT,
                last_activity_at TEXT, hidden INTEGER, archived INTEGER, source TEXT, model_config TEXT);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT,
                timestamp TEXT, active INTEGER, compacted INTEGER, display_order INTEGER,
                display_identity TEXT, display_kind TEXT, _compressed_summary INTEGER,
                display_metadata TEXT, reasoning TEXT, api_content TEXT);
        """)
        db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", ("pub", "Public", "/work", "1", "2", 0, 0, "chat", "{}"))
        db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", ("hidden", "Hidden", "/x", "1", "2", 1, 0, "chat", "{}"))
        db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", ("tool", "Tool", "/x", "1", "2", 0, 0, "tool", "{}"))
        db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)", ("delegate", "Delegate", "/x", "1", "2", 0, 0, "chat", '{"_delegate_from":"x"}'))
        rows = [
            (1, "pub", "user", "hello", "1", 1, 0, 1, "u", None, 0, "{}", "PRIVATE", "PRIVATE"),
            (2, "pub", "assistant", '{"type":"text","text":"public"}', "2", 1, 0, 2, "a", None, 0, '{"model_only":false}', "PRIVATE", "PRIVATE"),
            (3, "pub", "assistant", "old", "3", 0, 1, 3, "a", None, 0, "{}", "PRIVATE", "PRIVATE"),
            (4, "pub", "assistant", "hidden", "4", 1, 0, 4, "h", "hidden", 0, "{}", "PRIVATE", "PRIVATE"),
            (5, "pub", "assistant", "summary", "5", 1, 0, 5, "s", None, 1, "{}", "PRIVATE", "PRIVATE"),
            (6, "pub", "assistant", "model only", "6", 1, 0, 6, "m", None, 0, '{"model_only":true}', "PRIVATE", "PRIVATE"),
        ]
        db.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        db.commit()
        db.close()

    def test_public_session_and_message_rules(self):
        listed = remote_worker.handle({"op": "sessions", "agent": "hermes", "root": str(self.root)})
        self.assertEqual([row["session_id"] for row in listed["items"]], ["pub"])
        read = remote_worker.handle({"op": "read", "agent": "hermes", "root": str(self.root),
                                     "session_id": "pub"})
        self.assertEqual([row["text"] for row in read["items"]], ["hello", "public"])
        with self.assertRaises(ValueError):
            remote_worker.handle({"op": "read", "agent": "hermes", "root": str(self.root),
                                  "session_id": "hidden"})
        self.assertNotIn("PRIVATE", json.dumps(read))


if __name__ == "__main__":
    unittest.main()
