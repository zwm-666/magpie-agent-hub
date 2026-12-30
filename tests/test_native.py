import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hub import native, remote_worker
from hub.history import History
from hub.settings import Settings


class NativeMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.codex = self.base / "codex"
        self.root = self.codex / "sessions"
        self.root.mkdir(parents=True)
        self.transcript = self.root / "session.jsonl"
        self.sid = "native-session-42"
        self.settings = Settings(self.base / "settings.json")
        self.settings.data["roots"] = {"codex": str(self.root)}
        self.history = History(self.settings)

    def write_transcript(self, extra=()):
        records = [{"type": "session_meta", "payload": {"id": self.sid, "cwd": "/work"}}]
        records.extend(extra)
        self.transcript.write_text(
            "".join(json.dumps(row) + "\n" for row in records), encoding="utf-8")

    def write_index(self, title):
        (self.codex / "session_index.jsonl").write_text(
            json.dumps({"id": self.sid, "thread_name": title}) + "\n", encoding="utf-8")

    def test_index_title_wins_and_refreshes_without_transcript_change(self):
        self.write_transcript([{"type": "response_item", "payload": {"type": "message",
                              "role": "user", "content": "first prompt"}}])
        self.write_index("Initial native name")
        self.settings.grant("codex", True)
        self.assertEqual(self.history.sessions("codex")["items"][0]["title"], "Initial native name")
        self.write_index("Renamed natively")
        row = self.history.sessions("codex")["items"][0]
        self.assertEqual(row["title"], "Renamed natively")
        self.assertEqual(row["title_source"], "session_index")

    def test_removed_index_entry_restores_original_transcript_title(self):
        self.write_transcript([{"type": "thread_name", "thread_name": "Original"}])
        self.settings.grant("codex", True)
        self.write_index("Override")
        self.assertEqual(self.history.sessions("codex")["items"][0]["title"], "Override")
        (self.codex / "session_index.jsonl").write_text("", encoding="utf-8")
        row = self.history.sessions("codex")["items"][0]
        self.assertEqual((row["title"], row["title_source"]), ("Original", "session_jsonl"))

    def test_latest_index_rename_wins_past_read_limits(self):
        self.write_transcript()
        self.settings.grant("codex", True)
        self.write_index("Old")
        index = self.codex / "session_index.jsonl"
        with index.open("a", encoding="utf-8") as stream:
            stream.write(('{"id":"other","thread_name":"' + "x" * 200 + '"}\n') * 10000)
            stream.write(json.dumps({"id": self.sid, "thread_name": "Latest"}) + "\n")
        self.assertEqual(self.history.sessions("codex")["items"][0]["title"], "Latest")

    def test_non_metadata_titles_are_not_session_names(self):
        self.write_transcript([
            {"type": "response_item", "payload": {"type": "reasoning", "title": "PRIVATE"}},
            {"type": "event_msg", "payload": {"type": "tool_call", "title": "TOOL"}},
        ])
        self.settings.grant("codex", True)
        row = self.history.sessions("codex")["items"][0]
        self.assertEqual((row["title"], row["title_source"]), (self.sid, "session_id"))
        self.assertIsNone(native.native_title({"type": "user", "title": "Message title"}, "claude"))

    def test_missing_native_title_uses_session_id(self):
        self.write_transcript([{"type": "response_item", "payload": {"type": "message",
                              "role": "user", "content": "not a title"}}])
        self.settings.grant("codex", True)
        row = self.history.sessions("codex")["items"][0]
        self.assertEqual(row["title"], self.sid)
        self.assertEqual(row["title_source"], "session_id")

    def test_jsonl_native_title_is_used_without_index(self):
        self.write_transcript([
            {"type": "thread_name", "thread_name": "Old name"},
            {"type": "event_msg", "payload": {"type": "thread_name_updated", "thread_name": "JSONL native name"}},
        ])
        self.settings.grant("codex", True)
        row = self.history.sessions("codex")["items"][0]
        self.assertEqual(row["title"], "JSONL native name")
        self.assertEqual(row["title_source"], "session_jsonl")

    def test_metadata_paths_is_listed_without_history_grant_or_file_read(self):
        expected = str((self.codex / "session_index.jsonl").resolve())
        with patch.object(native, "read_session_index", side_effect=AssertionError("must not read")):
            self.assertEqual(self.history.metadata_paths("codex"), [expected])
        self.assertFalse(self.settings.granted("codex"))

    def test_session_index_symlink_is_not_read(self):
        self.write_transcript()
        outside = self.base / "outside.jsonl"
        outside.write_text(json.dumps({"id": self.sid, "thread_name": "outside"}) + "\n", encoding="utf-8")
        try:
            (self.codex / "session_index.jsonl").symlink_to(outside)
        except OSError:
            self.skipTest("symlink privilege unavailable")
        self.settings.grant("codex", True)
        row = self.history.sessions("codex")["items"][0]
        self.assertEqual(row["title"], self.sid)

    def test_late_claude_custom_title_is_found(self):
        claude_root = self.base / "claude" / "projects"
        claude_root.mkdir(parents=True)
        rows = [{"type": "user", "sessionId": self.sid,
                 "message": {"content": "first prompt"}}]
        rows.extend({"type": "assistant", "sessionId": self.sid,
                     "message": {"content": "reply"}} for _ in range(90))
        rows.append({"type": "custom-title", "sessionId": self.sid,
                     "customTitle": "Claude native rename"})
        (claude_root / "session.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        self.settings.data["roots"]["claude"] = str(claude_root)
        history = History(self.settings)
        self.settings.grant("claude", True)
        row = history.sessions("claude")["items"][0]
        self.assertEqual(row["title"], "Claude native rename")
        self.assertEqual(row["title_source"], "session_jsonl")

    def test_native_model_projection_filters_hidden_invalid_and_projects_config(self):
        (self.codex / "models_cache.json").write_text(json.dumps({"models": [
            {"slug": "native-visible", "display_name": "Visible native"},
            {"slug": "hidden-model", "display_name": "Hidden", "hidden": True},
            {"slug": "other-hidden", "visibility": "hide"},
            {"slug": "not-listed", "visibility": "none"},
            {"slug": "offline-model", "available": False},
            {"slug": "bad;--model", "display_name": "Invalid"},
        ]}), encoding="utf-8")
        (self.codex / "config.toml").write_text(
            'model = "native-visible"\napi_key = "DO_NOT_PROJECT"\n[other]\nmodel = "nested-model"\n',
            encoding="utf-8")
        result = native.read_models("codex", self.codex)
        self.assertEqual(result, {"items": [{"id": "native-visible", "name": "Visible native"}],
                                  "current": "native-visible", "source": "models_cache"})
        self.assertNotIn("DO_NOT_PROJECT", json.dumps(result))
        self.assertEqual(native.read_models("claude", self.codex),
                         {"items": [], "current": None, "source": "unsupported"})

    def test_model_text_inside_another_config_value_is_not_projected(self):
        config = self.codex / "config.toml"
        for quote in ('"""', "'''"):
            with self.subTest(quote=quote):
                config.write_text('instructions = ' + quote + '\nmodel = "PRIVATE"\n' +
                                  quote + '\n[profiles.example]\nmodel = "nested"\n', encoding="utf-8")
                self.assertEqual(native.read_models("codex", self.codex),
                                 {"items": [], "current": None, "source": "config"})

    def test_model_projection_without_stdlib_toml_parser(self):
        with patch.object(remote_worker, "tomllib", None):
            self.assertEqual(remote_worker.native_current(b'model = "chosen" # active\n'), "chosen")
            self.assertIsNone(remote_worker.native_current(b'[profile]\nmodel = "nested"\n'))
            self.assertIsNone(remote_worker.native_current(b'note = """\nmodel = "PRIVATE"\n"""\n'))

    @unittest.skipIf(os.name == "nt", "remote worker uses the Linux runtime path namespace")
    def test_worker_can_read_models_before_first_session(self):
        self.root.rmdir()
        (self.codex / "models_cache.json").write_text('[{"slug": "first"}]', encoding="utf-8")
        result = remote_worker.handle({"op": "models", "agent": "codex", "root": str(self.root)})
        self.assertEqual(result["items"], [{"id": "first", "name": "first"}])
        self.assertFalse(self.root.exists())
        with self.assertRaises(ValueError):
            remote_worker.handle({"op": "sessions", "agent": "codex", "root": str(self.root)})

    def test_worker_operations_run_from_standalone_python_c_source(self):
        if os.name == "nt":
            self.skipTest("remote worker uses the Linux runtime path namespace")
        source = (Path(remote_worker.__file__).read_text(encoding="utf-8"))
        (self.codex / "models_cache.json").write_text(
            json.dumps({"models": [{"slug": "remote-native", "display_name": "Remote Native"}]}),
            encoding="utf-8")
        (self.codex / "config.toml").write_text(
            'model = "remote-native"\nother = "PRIVATE"\n', encoding="utf-8")
        self.write_transcript([{"type": "response_item", "payload": {"type": "reasoning", "title": "PRIVATE"}}])
        requests = [
            {"op": "models", "agent": "codex", "root": str(self.root)},
            {"op": "metadata_paths", "agent": "codex", "root": str(self.root)},
        ]
        expected = [
            {"items": [{"id": "remote-native", "name": "Remote Native"}],
             "current": "remote-native", "source": "models_cache"},
            {"paths": [str(self.codex / "session_index.jsonl")]},
        ]
        for payload, projection in zip(requests, expected):
            completed = subprocess.run([sys.executable, "-I", "-c", source], input=json.dumps(payload),
                                       text=True, capture_output=True, check=True, cwd=str(self.base))
            self.assertEqual(json.loads(completed.stdout), projection)
        for title in (self.sid, "Initial", "Renamed"):
            if title != self.sid:
                self.write_index(title)
            payload = {"op": "sessions", "agent": "codex", "root": str(self.root)}
            completed = subprocess.run([sys.executable, "-I", "-c", source], input=json.dumps(payload),
                                       text=True, capture_output=True, check=True, cwd=str(self.base))
            self.assertEqual(json.loads(completed.stdout)["items"][0]["title"], title)


if __name__ == "__main__":
    unittest.main()
