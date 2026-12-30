import http.client
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from hub.agents import Agent, NAMES, Registry, public_events, resolve_command
from hub.history import History
from hub.jobs import Job, safe_error
from hub.mcp import serve as mcp_serve
from hub.service import Hub
from hub.settings import HubError, Settings
from hub.web import LocalServer


ROOT = Path(__file__).resolve().parents[1]
FAKE = str(ROOT / "tests/fake_agent.py")
SID = "11111111-1111-4111-8111-111111111111"


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")


def codex_rows(sid=SID, text="你好"):
    return [
        {"type": "session_meta", "payload": {"id": sid, "cwd": "/synthetic/work"}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}},
        {"type": "response_item", "payload": {"type": "reasoning", "text": "PRIVATE"}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "phase": "analysis", "content": [{"type": "output_text", "text": "PRIVATE"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "世界"}]}},
    ]


class Fixture(unittest.TestCase):
    def setUp(self):
        runtime = ROOT / ".runtime/tests"
        runtime.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=str(runtime))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = Settings(self.root / "settings.json")
        self.settings.add_workspace(str(self.root))
        self.settings.data["roots"] = {a: str(self.root / a) for a in ("codex", "claude", "hermes")}
        self.registry = Registry(self.settings, probe=False)
        for a in self.registry.items.values():
            a.command = []
        self.registry.items["codex"] = Agent("codex", [sys.executable, FAKE], "resume --json")
        self.hub = Hub(self.settings, self.registry)
        self.addCleanup(self.hub.close)

    def grant(self, agent="codex"):
        self.settings.grant(agent, True)

    def make_session(self):
        path = self.root / "codex/2026/12/rollout.jsonl"
        write_jsonl(path, codex_rows())
        return path


class SettingsTests(Fixture):
    def test_panel_grant_and_revocation_reach_existing_mcp_settings(self):
        other = Settings(self.settings.path)
        self.assertFalse(other.granted("codex"))
        self.settings.grant("codex", True)
        self.assertTrue(other.granted("codex"))
        self.settings.grant("codex", False)
        self.assertFalse(other.granted("codex"))
        directory = self.root / "new-workspace"
        directory.mkdir()
        self.settings.add_workspace(str(directory))
        self.assertEqual(other.workspace(str(directory)), str(directory.resolve()))
        self.settings.add_remote_workspace("docker:synthetic", "/project")
        self.assertEqual(other.workspace("/project", "docker:synthetic"), "/project")

    def test_deleted_settings_revoke_cached_access(self):
        self.grant()
        other = Settings(self.settings.path)
        self.assertTrue(other.granted("codex"))
        self.settings.path.unlink()
        self.assertFalse(other.granted("codex"))
        with self.assertRaises(HubError):
            other.workspace(str(self.root))

    def test_grants_persist_without_content(self):
        self.grant()
        restored = Settings(self.settings.path)
        self.assertTrue(restored.granted("codex"))
        self.assertNotIn("messages", restored.data)
        self.settings.grant("codex", False)
        self.assertFalse(self.settings.granted("codex"))

    def test_workspace_must_be_explicit_and_existing(self):
        other = self.root / "other"
        other.mkdir()
        with self.assertRaisesRegex(HubError, "授权"):
            self.settings.workspace(str(other))
        self.settings.add_workspace(str(other))
        self.assertEqual(self.settings.workspace(str(other)), str(other.resolve()))
        with self.assertRaises(HubError):
            self.settings.workspace("relative")


class HistoryTests(Fixture):
    def test_no_read_before_grant(self):
        self.make_session()
        with self.assertRaises(HubError) as result:
            self.hub.history.sessions("codex")
        self.assertEqual(result.exception.code, "history_denied")

    def test_codex_metadata_and_public_history(self):
        self.make_session()
        self.grant()
        rows = self.hub.history.sessions("codex")["items"]
        self.assertEqual(rows[0]["session_id"], SID)
        self.assertEqual(rows[0]["title"], "你好")
        result = self.hub.history.read("codex:" + SID)
        self.assertEqual([x["text"] for x in result["items"]], ["你好", "世界"])
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_claude_excludes_thinking_and_tools(self):
        path = self.root / "claude/project/session.jsonl"
        write_jsonl(path, [
            {"type": "user", "sessionId": SID, "message": {"content": "你好"}},
            {"type": "assistant", "sessionId": SID, "message": {"content": [{"type": "thinking", "thinking": "PRIVATE"}, {"type": "text", "text": "公开回复"}]}},
            {"type": "user", "sessionId": SID, "message": {"content": [{"type": "tool_result", "content": "PRIVATE_TOOL"}]}},
        ])
        self.grant("claude")
        result = self.hub.history.read("claude:" + SID)
        self.assertEqual([x["text"] for x in result["items"]], ["你好", "公开回复"])

    def test_malformed_records_and_pagination(self):
        path = self.make_session()
        path.write_bytes(b'{"type":"session_meta","payload":[1]}\n{"type":"response_item","payload":[1]}\n' + path.read_bytes())
        with path.open("ab") as f:
            f.write(b"not json\n{\"partial\":\n")
        self.grant()
        result = self.hub.history.read("codex:" + SID, 1, 1)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["items"][0]["text"], "世界")

    def test_revocation_is_immediate(self):
        self.make_session()
        self.grant()
        self.hub.history.sessions("codex")
        self.settings.grant("codex", False)
        with self.assertRaises(HubError):
            self.hub.history.read("codex:" + SID)

    def test_session_path_cannot_escape(self):
        self.grant()
        with self.assertRaises(HubError):
            self.hub.history.read("codex:../../secrets")

    def test_symlink_outside_root_is_not_read(self):
        root = self.root / "codex"
        root.mkdir()
        outside = self.root / "outside.jsonl"
        write_jsonl(outside, codex_rows())
        try:
            (root / "link.jsonl").symlink_to(outside)
        except OSError:
            self.skipTest("symlink privilege unavailable")
        self.grant()
        self.assertEqual(self.hub.history.sessions("codex")["total"], 0)

    def test_large_message_is_marked_truncated(self):
        write_jsonl(self.root / "codex/test.jsonl", codex_rows(text="中" * 70000))
        self.grant()
        m = self.hub.history.read("codex:" + SID)["items"][0]
        self.assertTrue(m["truncated"])
        self.assertEqual(len(m["text"]), 64000)


class AgentTests(Fixture):
    def test_capabilities_require_help_evidence(self):
        self.assertFalse(Agent("codex", ["codex"]).capabilities()["send"])
        self.assertTrue(self.registry.get("codex").capabilities()["send"])
        self.assertFalse(Agent("gemini", ["gemini"]).capabilities()["send"])

    def test_resume_uuid_and_option_injection(self):
        with self.assertRaises(HubError):
            self.registry.get("codex").argv("--dangerously-bypass-approvals-and-sandbox")
        self.assertEqual(self.registry.get("codex").argv(SID)[-2:], [SID, "-"])

    def test_no_reasoning_or_tool_events(self):
        for kind in ("reasoning", "command_execution", "tool_call"):
            self.assertEqual(public_events("codex", {"type": "item.completed", "item": {"type": kind, "text": "PRIVATE"}}), [])
        self.assertEqual(public_events("claude", {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "PRIVATE"}}}), [])

    def test_claude_unicode_delta(self):
        e = public_events("claude", {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "你好🌱"}}})
        self.assertEqual(e[0]["text"], "你好🌱")

    def test_batch_shim_is_never_executed(self):
        shim = self.root / "unknown.cmd"
        shim.write_text("echo hostile", encoding="utf-8")
        self.assertEqual(resolve_command(str(shim), "hermes"), [])


class JobTests(Fixture):
    def start_and_wait(self, prompt="你好", sid=None):
        result = self.hub.call("message_send", {"agent": "codex", "message": prompt,
                                                "workspace": str(self.root), "session_id": sid})
        job = self.hub.jobs.get(result["job_id"])
        self.assertTrue(job.finished.wait(10))
        return job

    def test_end_to_end_unicode_prompt_is_stdin(self):
        prompt = "你好 & $(touch HACKED) --model other\n第二行🌱"
        job = self.start_and_wait(prompt)
        self.assertEqual(job.status, "completed")
        reply = next(x for x in job.poll()["events"] if x["type"] == "message")
        self.assertEqual(reply["text"], "合成回复：" + prompt)
        self.assertNotIn(prompt, " ".join(job.argv))
        self.assertFalse((self.root / "HACKED").exists())
        self.assertNotIn("PRIVATE", json.dumps(job.poll()))

    def test_resume_keeps_native_id(self):
        self.grant()
        job = self.start_and_wait("继续", SID)
        self.assertEqual(job.session_id, SID)
        self.assertIn("resume", job.argv)

    def test_resume_requires_history_grant(self):
        with self.assertRaises(HubError):
            self.hub.jobs.start("codex", "继续", str(self.root), SID)

    def test_new_conversation_can_continue_without_broad_history_grant(self):
        first = self.start_and_wait("第一次")
        second = self.start_and_wait("第二次", first.session_id)
        self.assertEqual(second.status, "completed")
        self.assertFalse(self.settings.granted("codex"))

    def test_failure_has_exit_status_and_error(self):
        job = self.start_and_wait("FAIL")
        self.assertEqual(job.exit_code, 7)
        self.assertEqual(job.status, "failed")
        self.assertTrue(any(e["type"] == "error" for e in job.poll()["events"]))

    def test_cancel_and_reap_process(self):
        result = self.hub.jobs.start("codex", "WAIT", str(self.root))
        job = self.hub.jobs.get(result["job_id"])
        deadline = time.monotonic() + 5
        while job.process is None and time.monotonic() < deadline:
            time.sleep(.01)
        job.cancel()
        self.assertTrue(job.finished.wait(10))
        self.assertEqual(job.status, "cancelled")
        self.assertIsNotNone(job.process.poll())

    def test_duplicate_resume_rejected_until_finish(self):
        self.grant()
        first = self.hub.jobs.start("codex", "WAIT", str(self.root), SID)
        with self.assertRaises(HubError) as result:
            self.hub.jobs.start("codex", "again", str(self.root), SID)
        self.assertEqual(result.exception.code, "session_busy")
        self.hub.jobs.get(first["job_id"]).cancel()

    def test_error_redacts_obvious_credentials(self):
        self.assertNotIn("sk-abcdefghijk123", safe_error("bad sk-abcdefghijk123"))

    def test_finished_job_does_not_claim_cancellation(self):
        job = self.start_and_wait()
        result = job.cancel()
        self.assertFalse(result["accepted"])
        self.assertTrue(result["already_finished"])
        self.assertEqual(job.status, "completed")

    def test_remote_cancel_failure_is_reported_as_unconfirmed(self):
        result = self.hub.jobs.start("codex", "WAIT", str(self.root))
        job = self.hub.jobs.get(result["job_id"])
        deadline = time.monotonic() + 5
        while job.process is None and time.monotonic() < deadline:
            time.sleep(.01)
        def failed_cancel():
            raise HubError("remote_cancel_unconfirmed", "未确认远端取消")
        job.cancel_hook = failed_cancel
        reply = job.cancel()
        self.assertFalse(reply["confirmed"])
        self.assertEqual(reply["status"], "cancel_unconfirmed")
        self.assertTrue(job.finished.wait(10))
        self.assertEqual(job.status, "cancel_unconfirmed")


class ProtocolTests(Fixture):
    def test_mcp_initialize_list_call_and_denied_grant(self):
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "agents_list", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "session_read", "arguments": {"session": "codex:" + SID}}},
        ]
        out = io.StringIO()
        mcp_serve(self.hub, io.StringIO("\n".join(json.dumps(x) for x in lines)), out)
        responses = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual(len(responses), 4)
        self.assertEqual(len(responses[1]["result"]["tools"]), 6)
        self.assertFalse(responses[2]["result"]["isError"])
        self.assertTrue(responses[3]["result"]["isError"])

    def test_http_auth_host_origin_csrf_and_unicode_roundtrip(self):
        server = LocalServer(self.hub)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def request(method, path, data=None, headers=None):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            connection.request(method, path, data, headers or {})
            r = connection.getresponse()
            status, body, cookie = r.status, r.read(), r.getheader("Set-Cookie")
            connection.close()
            return status, body, cookie
        self.assertEqual(request("GET", "/api/status")[0], 401)
        self.assertEqual(request("GET", "/", headers={"Host": "attacker.example"})[0], 403)
        code, _, cookie = request("GET", "/bootstrap?token=" + server.token)
        self.assertEqual(code, 303)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        headers = {"Cookie": cookie.split(";")[0], "Content-Type": "application/json"}
        data = json.dumps({"name": "agents_list", "arguments": {}})
        self.assertEqual(request("POST", "/api/call", data, headers)[0], 403)
        headers["Origin"] = "http://attacker.example"
        self.assertEqual(request("POST", "/api/call", data, headers)[0], 403)
        headers["Origin"] = server.origin
        code, body, _ = request("POST", "/api/call", data, headers)
        self.assertEqual(code, 200)
        self.assertFalse(json.loads(body)["model_gateway"])
        self.assertEqual(request("GET", "/", headers={"Cookie": headers["Cookie"]})[0], 200)
        code, body, _ = request("POST", "/api/grant", json.dumps({"agent": "codex", "allowed": True}), headers)
        self.assertEqual(code, 200)
        self.assertTrue(self.settings.granted("codex"))

    def test_real_stdio_process(self):
        self.settings.save()
        payload = "\n".join(json.dumps(x) for x in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "agents_list"}},
        ]) + "\n"
        # Isolate PATH to prevent probes of real user Agent installations in this subprocess.
        env = dict(os.environ, PATH="", PYTHONIOENCODING="utf-8")
        result = subprocess.run([sys.executable, str(ROOT / "run.py"), "--config", str(self.settings.path), "mcp"],
                                input=payload, capture_output=True, encoding="utf-8", env=env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        responses = [json.loads(x) for x in result.stdout.splitlines()]
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(len(responses[1]["result"]["tools"]), 6)


if __name__ == "__main__":
    unittest.main()
