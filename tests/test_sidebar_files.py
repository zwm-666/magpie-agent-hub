import base64
import json
from pathlib import Path
from unittest.mock import patch

from hub import sidebar, native
from hub.settings import HubError
from test_hub import Fixture, SID


def file(name, data):
    return {"name": name, "data": base64.b64encode(data).decode()}


class SidebarAndComposer(Fixture):
    def test_native_order_and_projectless_override(self):
        paths = [str(self.root / name) for name in ("a", "b", "c")]
        source = {"local-projects": {k: dict(id=k, name=k, rootPaths=roots, private="omitted")
                                    for k, roots in [("a", paths[:2]), ("b", paths[2:])]},
                  "project-order": ["a", "b"], "pinned-project-ids": ["b"],
                  "thread-project-assignments": {SID: dict(projectId="a", projectKind="local")},
                  "sidebar-project-thread-orders": {"a": dict(threadIds=[SID])},
                  "pinned-thread-ids": [SID]}
        result = sidebar.project_sidebar(source)
        self.assertEqual([p["name"] for p in result["projects"]], ["b", "a"])
        self.assertEqual(result["projects"][1]["thread_order"], [SID])
        self.assertEqual(result["projects"][1]["roots"], paths[:2])
        self.assertEqual(result["membership"][SID], paths[0])
        self.assertEqual(result["pinned"], [SID])
        self.assertNotIn("omitted", json.dumps(result))
        source["projectless-thread-ids"] = [SID]
        self.assertIsNone(sidebar.project_sidebar(source)["membership"][SID])

    def test_mcp_and_ungranted_status_cannot_read_sidebar(self):
        with patch.object(sidebar, "desktop", side_effect=AssertionError):
            self.assertEqual(self.hub.status()["desktop_sidebar"], {})
            self.grant()
            self.assertEqual(self.hub.call("agents_list", {})["desktop_sidebar"], {})

    def test_effort_projection_and_explicit_send_with_attachments(self):
        model = {"slug": "demo", "supported_reasoning_levels": [{"effort": "high"}, {"effort": "other"}]}
        (self.root / "models_cache.json").write_text(json.dumps([model]))
        info = native.project_remote_models(native.read_models("codex", self.root))
        self.assertEqual(info["items"][0]["efforts"], ["high"])
        adapter = self.registry.items["codex"]
        adapter.help_text += " --model --image --effort"
        adapter.resume_help_text = adapter.help_text
        self.grant()
        args = dict(agent="codex", message="CHECK_IMAGE", workspace=str(self.root), model="demo",
                    effort="high", attachments=[file("图.png", bytes.fromhex("89504E470D0A1A0A")),
                                                file("测试.md", "附件正文".encode())])
        with patch.object(self.registry, "models", return_value=info):
            for sid in (None, SID):
                job = self.hub.jobs.get(self.hub.call("message_send", dict(args, session_id=sid))["job_id"])
                self.assertTrue(job.finished.wait(10))
                self.assertEqual(job.status, "completed")
                self.assertIn("附件正文", str(job.poll()))
                self.assertNotIn("附件正文", str(job.argv))
                self.assertEqual(job.argv[job.argv.index("--effort")+1], "high")
                self.assertFalse(Path(job.argv[-1].split("=", 1)[1]).exists())
            with self.assertRaises(HubError):
                self.hub.call("message_send", dict(args, effort="low"))

    def test_reject_paths_binary_and_unsupported_resume(self):
        self.grant()
        for name in ("../file.md", "auth.json", "wrong.jpg", "data.exe", "bad.txt"):
            with self.assertRaises(HubError):
                self.hub.jobs.start("codex", "read", str(self.root), attachments=[file(name, bytes([255]))])
        with self.assertRaises(HubError) as error:
            self.hub.jobs.start("codex", "image", str(self.root), SID,
                                attachments=[file("a.jpg", bytes.fromhex("FFD8FF"))])
        self.assertEqual(error.exception.code, "unsupported_image")
        self.assertFalse(self.hub.jobs.items)
