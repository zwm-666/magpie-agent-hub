import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from hub import codex_metadata
from hub.agents import Agent
from hub.history import History
from hub.runtimes import Runtime
from hub.settings import HubError, Settings
from hub.web import Handler
from test_hub import Fixture, SID


FAKE = Path(__file__).with_name("fake_app_server.py").resolve()


class NativeMetadataTests(Fixture):
    def setUp(self):
        super().setUp()
        self.home = self.root / "fixture-home"
        self.sessions = self.home / "sessions"
        self.sessions.mkdir(parents=True)
        self.file = self.sessions / "fixture.jsonl"
        self.file.touch()
        self.project = self.root / "项目一"
        self.project.mkdir()
        self.path = self.settings.add_workspace(str(self.project))
        self.settings.data["roots"]["codex"] = str(self.sessions)
        self.registry.get("codex").command = [sys.executable, str(FAKE)]
        self.hub.jobs.history = self.hub.history = History(self.settings, self.registry)
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.state = self.home / "fixture.json"
        self.log = self.home / "calls"
        self.data = {
            "project": {"id": "native-project", "name": "初始项目", "roots": [{"path": self.path}],
                        "metadata": {"hidden": "fixture-only"}},
            "thread": {"id": SID, "cwd": self.path, "path": str(self.file), "name": "初始会话",
                       "ephemeral": False, "status": {"type": "notLoaded"}, "turns": [],
                       "preview": "fixture-only"},
        }
        self.save()
        self.grant()

    def save(self, mode=""):
        self.data["mode"] = mode
        self.state.write_text(json.dumps(self.data), encoding="utf-8")

    def calls(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def methods(self):
        return [call["method"] for call in self.calls()]

    def change(self, kind="session", **updates):
        body = {"agent": "codex", "action": "rename", "kind": kind,
                "id": SID if kind == "session" else self.path, "name": "更新 🪶 原生名称"}
        body.update(updates)
        return body

    def denied(self, code, body):
        with self.assertRaises(HubError) as exc:
            self.hub.native_metadata(body)
        self.assertEqual(exc.exception.code, code)
        self.assertNotIn("fixture-writer-diagnostic", str(exc.exception))
        self.assertFalse(self.hub.jobs.metadata_writes)

    def test_project_and_session_round_trip_and_public_status(self):
        self.save("pages")
        with patch.object(self.hub.history, "sessions", side_effect=AssertionError("no transcript scan")):
            status = self.hub.status()["native_metadata_by_agent"]
            self.assertNotIn("fixture-only", json.dumps(status))
            self.assertEqual(status["codex"]["projects"][0]["name"], "初始项目")
            self.assertEqual(status["codex"]["sessions"][0]["session_id"], SID)
            self.assertEqual(status["claude"]["code"], "unsupported")
            self.assertEqual(status["hermes"]["code"], "unsupported")
            for kind, method, read in (("project", "project/update", "project/read"),
                                       ("session", "thread/name/set", "thread/list")):
                body = self.change(kind)
                result = self.hub.native_metadata(body)
                self.assertIs(result["verified"], True)
                item = result["item"]
                self.assertEqual((item["id"], item["path"], item["name"]), (body["id"], self.path, body["name"]))
                self.assertTrue(item["can_rename"])
                self.assertFalse(item["can_pin"])
                self.assertIn("置顶", item["pin_reason"])
                self.assertEqual(self.methods()[-3:], [read, method, read])
                self.assertEqual(self.methods().count(method), 1)
        self.assertTrue(self.project.is_dir())
        self.assertEqual(self.file.read_bytes(), b"")
        fresh = self.hub.status()["native_metadata_by_agent"]["codex"]
        self.assertEqual(fresh["projects"][0]["name"], body["name"])
        self.assertEqual(fresh["sessions"][0]["name"], body["name"])
        self.assertEqual(json.loads(self.state.read_bytes())["project"]["metadata"], {"hidden": "fixture-only"})
        self.assertNotIn(body["name"], self.settings.path.read_text(encoding="utf-8"))

    def test_panel_only_origin_login_and_validation(self):
        handler = object.__new__(Handler)
        handler.path = "/api/native-metadata"
        handler.server = SimpleNamespace(hub=self.hub, origin="http://127.0.0.1:9876", server_port=9876)
        body = json.dumps(self.change()).encode()
        handler.headers = {"Host": "127.0.0.1:9876", "Content-Type": "application/json",
                           "Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.reply = Mock()
        handler.authenticated = Mock(return_value=False)
        handler.do_POST()
        self.assertEqual(handler.reply.call_args.args[0], 403)
        handler.headers["Origin"] = handler.server.origin
        handler.do_POST()
        self.assertEqual(handler.reply.call_args.args[0], 401)
        self.assertFalse(self.calls())
        handler.authenticated.return_value = True
        handler.do_POST()
        self.assertEqual(handler.reply.call_args.args[0], 200)
        self.assertTrue(handler.reply.call_args.args[1]["verified"])
        with self.assertRaises(HubError) as err:
            self.hub.call("native_metadata", self.change())
        self.assertEqual(err.exception.code, "unknown_tool")
        self.assertEqual(self.hub.call("agents_list", {})["native_metadata_by_agent"], {})
        self.assertEqual(self.methods().count("thread/name/set"), 1)

    def test_read_only_catalog_does_not_grant_workspace_or_expose_hidden_models(self):
        self.registry.get("codex").help_text += " --model"
        self.data["thread"].update(projectId="native-project", model="visible", reasoningEffort="high")
        self.save()
        self.settings.data["workspaces"] = []
        self.settings.save()
        status = self.hub.status()
        meta = status["native_metadata_by_agent"]["codex"]
        self.assertEqual(meta["catalog"][0]["project_id"], meta["sessions"][0]["project_id"])
        self.assertFalse(meta["sessions"][0]["can_rename"])
        self.assertEqual(meta["sessions"][0]["model"], "visible")
        self.assertEqual(status["workspaces"], [])
        self.assertEqual(status["models_by_agent"]["codex"]["items"],
                         [{"id": "visible", "name": "Visible", "efforts": ["high"]}])
        self.denied("workspace_denied", self.change("project"))

    def test_grants_environment_and_whitelist(self):
        for fields in ({"name": ""}, {"name": "a\nb"}, {"name": "x" * 101}, {"name": 2},
                       {"id": "codex:" + SID}, {"metadata": {}}, {"root": "/tmp"},
                       {"command": []}, {"action": "move"}, {"pinned": True}):
            self.denied("invalid_arguments", self.change(**fields))
        for kind in ("project", "session"):
            body = self.change(kind, action="pin", pinned=True)
            del body["name"]
            self.denied("pin_unsupported", body)
        for target in ("claude", "hermes"):
            self.denied("unsupported", self.change(agent=target))
        self.denied("workspace_denied", self.change("project", id=str(self.sessions)))
        self.denied("unknown_agent", self.change(agent="docker:unknown/codex"))
        other = Settings(self.settings.path)
        other.grant("codex", False)
        self.denied("history_denied", self.change())
        self.assertEqual(self.hub.status()["native_metadata_by_agent"]["codex"]["sessions"], [])
        self.assertFalse(self.calls())

    def test_active_and_external_writer_failures_are_terminal(self):
        self.data["thread"]["status"]["type"] = "active"
        self.save()
        self.denied("active_writer_conflict", self.change())
        self.assertNotIn("thread/name/set", self.methods())
        self.data["thread"]["status"]["type"] = "idle"
        for mode in ("writer", "stderr", "failed", "stale"):
            self.save(mode)
            before = self.state.read_bytes()
            writes = self.methods().count("thread/name/set")
            self.denied("active_writer_conflict" if mode in ("writer", "stderr") else "native_unverified",
                        self.change())
            self.assertEqual(self.methods().count("thread/name/set"), writes + 1)
            self.assertEqual(before, self.state.read_bytes())
        self.save("stale")
        self.denied("native_unverified", self.change("project"))
        self.assertEqual(self.methods().count("project/update"), 1)

    def test_unknown_schema_ambiguous_roots_and_wrong_domain(self):
        for mode, code in (("unknown", "native_schema"), ("ambiguous", "native_not_found"),
                           ("mismatch", "native_not_found"), ("other_home", "native_domain"),
                           ("version", "native_schema")):
            self.save(mode)
            self.denied(code, self.change("project"))
        self.save("unknown")
        self.denied("native_schema", self.change())
        self.data["project"]["roots"].append({"path": str(self.sessions)})
        self.data["thread"]["cwd"] = str(self.sessions)
        self.save()
        self.denied("native_not_found", self.change("project"))
        self.denied("native_not_found", self.change())
        self.denied("native_not_found", self.change(id="22222222-2222-4222-8222-222222222222"))
        with patch.dict(os.environ, {"CODEX_HOME": str(self.root)}):
            self.denied("native_domain", self.change())
        self.assertNotIn("project/update", self.methods())
        self.assertNotIn("thread/name/set", self.methods())

    def test_independent_capabilities_and_unregistered_workspace(self):
        for missing, available in (("project", "session"), ("session", "project")):
            self.save("no_" + ("projects" if missing == "project" else "threads"))
            result = self.hub.status()["native_metadata_by_agent"]["codex"]
            self.assertEqual(result[missing + "s"], [])
            self.assertIn("格式", result[missing + "_reason"])
            self.assertTrue(result[available + "s"][0]["can_rename"])
        self.save("not_registered")
        result = self.hub.status()["native_metadata_by_agent"]["codex"]
        self.assertFalse(result["projects"][0]["can_rename"])
        self.assertTrue(result["projects"][0]["rename_reason"])
        self.denied("native_not_found", self.change("project"))
        self.assertNotIn("project/update", self.methods())

    def test_running_panel_job_blocks_rename_without_interrupting_writer(self):
        job = SimpleNamespace(agent="codex", session_id=SID, finished=threading.Event())
        self.hub.jobs.items["fixture"] = job
        try:
            with self.assertRaises(HubError) as err:
                self.hub.native_metadata(self.change())
            self.assertEqual(err.exception.code, "active_writer_conflict")
            self.assertFalse(job.finished.is_set())
            self.assertFalse(self.calls())
        finally:
            del self.hub.jobs.items["fixture"]

    def test_symlinks_and_out_of_root_are_rejected(self):
        outside = self.root / "outside.jsonl"
        outside.touch()
        self.data["thread"]["path"] = str(outside)
        self.save()
        self.denied("native_domain", self.change())
        self.assertEqual(self.hub.status()["native_metadata_by_agent"]["codex"]["sessions"], [])
        self.data["thread"]["path"] = str(self.file)
        self.save()
        self.file.unlink()
        try:
            self.file.symlink_to(outside)
        except OSError:
            self.skipTest("symlink unavailable")
        self.denied("native_domain", self.change())
        self.file.unlink()
        self.file.touch()
        self.project.rmdir()
        self.project.symlink_to(self.sessions, target_is_directory=True)
        self.denied("workspace_denied", self.change("project"))
        (self.home / "session_index.jsonl").symlink_to(outside)
        self.denied("native_domain", self.change())
        self.assertEqual(outside.read_bytes(), b"")
        self.assertNotIn("thread/name/set", self.methods())
        self.assertNotIn("project/update", self.methods())

    def test_concurrent_rename_job_refresh_and_revocation(self):
        started, release = threading.Event(), threading.Event()
        original = codex_metadata.read_session
        errors = []

        def pause(*args):
            result = original(*args)
            started.set()
            release.wait(5)
            return result

        def write():
            try:
                self.hub.native_metadata(self.change())
            except HubError as exc:
                errors.append(exc.code)

        with patch.object(codex_metadata, "read_session", side_effect=pause):
            worker = threading.Thread(target=write)
            worker.start()
            try:
                self.assertTrue(started.wait(5))
                for operation in (lambda: self.hub.native_metadata(self.change()), self.hub.refresh,
                                  lambda: self.hub.jobs.start("codex", "fixture", self.path, SID)):
                    with self.assertRaises(HubError) as exc:
                        operation()
                    self.assertEqual(exc.exception.code, "busy")
                Settings(self.settings.path).grant("codex", False)
            finally:
                release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, ["history_denied"])
        self.assertNotIn("thread/name/set", self.methods())
        self.assertFalse(self.hub.jobs.metadata_writes)

    @unittest.skipIf(os.name == "nt", "worker runs in the Linux runtime namespace")
    def test_standalone_worker_binds_remote_probe_home_cli_and_workspace(self):
        runtime = Runtime("docker:fixture", "fixture", "docker", ["docker", "exec", "fixture"])
        target = runtime.id + "/codex"
        # Exercise the real isolated source and stdin transport without Docker.
        entry = self.root / "fixture.js"
        entry.write_bytes(FAKE.read_bytes())
        info = {"python": sys.executable, "node": sys.executable, "executables": {"codex": str(entry)},
                "roots": {"codex": str(self.sessions)}}
        self.registry.runtimes[runtime.id] = runtime
        self.registry.items[target] = Agent("codex", [sys.executable, str(entry)], runtime=runtime,
                                            remote_python=sys.executable)
        self.registry.remote_targets[target] = {"runtime": runtime, "agent": "codex",
                                                "python": sys.executable, "root": str(self.sessions)}
        self.hub.history = History(self.settings, self.registry)
        self.hub.jobs.history = self.hub.history
        body = self.change("project", agent=target)
        self.denied("history_denied", body)
        self.grant(target)
        self.denied("workspace_denied", body)
        self.settings.add_remote_workspace(runtime.id, self.path)

        def isolated(argv, input_data, **kwargs):
            self.assertEqual(argv[:4], ["docker", "exec", "-i", "fixture"])
            self.assertEqual(argv[4:7], [sys.executable, "-I", "-c"])
            self.assertNotIn(self.path, " ".join(argv))
            self.assertLess(len(argv[-1]), 15 * 1024)
            result = subprocess.run(argv[4:], cwd=self.root, input=input_data, capture_output=True, timeout=10)
            return result.returncode, result.stdout, result.stderr

        with patch.object(runtime, "probe", return_value=info), patch("hub.runtimes._run", side_effect=isolated):
            from hub.native import request_metadata
            status = request_metadata(self.hub.history, self.registry.get(target), target)
            self.assertEqual(status["sessions"][0]["session_id"], SID)
            self.assertNotIn("fixture-only", json.dumps(status))
            self.assertTrue(self.hub.native_metadata(body)["verified"])
            self.assertTrue(self.hub.native_metadata(self.change(agent=target))["verified"])
            with patch.dict(os.environ, {"CODEX_HOME": str(self.root)}):
                self.denied("native_domain", body)
            info["roots"]["codex"] = str(self.root)
            self.denied("native_domain", body)
            info["roots"]["codex"] = str(self.sessions)
            info["executables"]["codex"] = "/other/codex"
            self.denied("native_domain", body)
        self.assertEqual(self.methods().count("project/update"), 1)
        self.assertEqual(self.methods().count("thread/name/set"), 1)

        row = codex_metadata.item("project", self.path, self.path, body["name"])
        for reply in ({"verified": False, "item": row},
                      {"verified": True, "item": dict(row, name="different")},
                      {"verified": True, "item": dict(row, id="/other", path="/other")}):
            with patch.object(runtime, "request", return_value=reply):
                with self.assertRaises(HubError) as err:
                    self.hub.native_metadata(body)
                self.assertIn(err.exception.code, ("native_unverified", "native_schema"))
