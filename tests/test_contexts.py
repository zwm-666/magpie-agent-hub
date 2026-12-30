import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from hub.agents import Agent
from hub.history import History
from hub.settings import HubError
from test_hub import Fixture, SID, FAKE


class DummyRuntime:
    id = "docker:synthetic"
    label = "Docker / synthetic"
    kind = "docker"

    def wrap(self, argv, interactive=False, cwd=None):
        return ["docker", "exec"] + (["-i"] if interactive else []) + (["--workdir", cwd] if cwd else []) + ["synthetic-id"] + argv

    def request(self, payload):
        if payload["op"] == "workspace":
            if payload["path"] != "/project":
                raise ValueError("invalid remote directory")
            return {"path": "/project"}
        if payload["op"] == "sessions":
            return {"items": [{"id": "codex:" + SID, "session_id": SID, "agent": "codex", "cwd": "/project", "title": "合成容器会话", "updated": 1}], "total": 1}
        return {"items": [{"role": "assistant", "text": "远端合成回复"}], "total": 1}


class ContextTests(Fixture):
    def setUp(self):
        super().setUp()
        self.runtime = DummyRuntime()
        self.target = self.runtime.id + "/codex"
        self.registry.runtimes[self.runtime.id] = self.runtime
        self.registry.items[self.target] = Agent("codex", [sys.executable, FAKE], "resume --json",
                                                  runtime=self.runtime, remote_python="/usr/bin/python3")
        self.registry.remote_targets[self.target] = {"runtime": self.runtime, "agent": "codex", "root": "/home/synthetic/.codex/sessions", "python": "/usr/bin/python3"}
        self.hub.history = History(self.settings, self.registry)
        self.hub.jobs.history = self.hub.history

    def test_runtime_identity_and_workspace_are_separate(self):
        self.assertEqual(self.hub.add_workspace("/project", self.runtime.id), "/project")
        self.assertEqual(self.settings.workspace("/project", self.runtime.id), "/project")
        with self.assertRaises(HubError):
            self.settings.workspace(str(self.root), self.runtime.id)
        self.assertEqual(self.registry.get(self.target).key, "codex")
        self.assertNotEqual(self.registry.get(self.target), self.registry.get("codex"))

    def test_native_history_grant_does_not_authorize_container(self):
        self.grant("codex")
        with self.assertRaises(HubError):
            self.hub.history.sessions(self.target)
        self.grant(self.target)
        rows = self.hub.history.sessions(self.target)
        self.assertEqual(rows["items"][0]["id"], self.target + ":" + SID)
        self.assertEqual(self.hub.history.read(self.target + ":" + SID)["items"][0]["text"], "远端合成回复")

    def test_remote_send_uses_target_parser_and_retains_original_model(self):
        self.hub.add_workspace("/project", self.runtime.id)
        with patch("hub.remote_execution.supervised", side_effect=lambda runtime, python, command, cwd, token, images=False: command), patch("hub.remote_execution.cleanup_remote"):
            result = self.hub.jobs.start(self.target, "容器合成消息", "/project")
        job = self.hub.jobs.get(result["job_id"])
        self.assertTrue(job.finished.wait(10))
        self.assertEqual(job.status, "completed")
        self.assertEqual(job.parser_agent, "codex")
        self.assertNotIn("--model", job.argv)
        self.assertEqual(job.poll()["agent"], self.target)
        self.assertTrue(any(e.get("text") == "合成回复：容器合成消息" for e in job.poll()["events"]))

    def test_remote_models_only_expose_public_fields_and_valid_choices(self):
        self.registry.probing_enabled = True
        self.registry.get(self.target).help_text += " --model"
        worker_result = {"items": [{"id": "visible", "name": "Visible", "extra": "PRIVATE"},
                                   {"id": "hidden", "visibility": "hide"}, {}, None, {"id": "--flag"}],
                         "current": "visible", "source": "models_cache", "config": {"extra": "PRIVATE"}}
        with patch.object(self.runtime, "request", return_value=worker_result):
            models = self.hub.status()["models_by_agent"][self.target]
        self.assertEqual(models, {"items": [{"id": "visible", "name": "Visible"}],
                                  "current": "visible", "source": "models_cache"})
        with self.assertRaises(HubError) as error:
            self.hub.jobs.start(self.target, "hello", "/project", model="hidden")
        self.assertEqual(error.exception.code, "invalid_model")
        self.assertFalse(self.hub.jobs.items)

    def test_remote_timeout_does_not_break_other_targets(self):
        self.registry.probing_enabled = True
        self.registry.get(self.target).help_text += " --model"
        with patch.object(self.runtime, "request", side_effect=subprocess.TimeoutExpired("worker", 1)):
            status = self.hub.status()
        self.assertEqual(status["models_by_agent"][self.target]["items"], [])
        self.assertEqual(status["history_metadata_paths"][self.target], [])
        local = next(agent for agent in status["agents"] if agent["id"] == "codex")
        self.assertTrue(local["capabilities"]["send"])


if __name__ == "__main__":
    unittest.main()
