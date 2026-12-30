import json

from hub.agents import public_events
from test_hub import Fixture, SID


class WriterConflictTests(Fixture):
    def run_resume(self, case):
        self.grant()
        result = self.hub.jobs.start("codex", "SYNTHETIC_WRITER_" + case, str(self.root), SID)
        job = self.hub.jobs.get(result["job_id"])
        self.assertTrue(job.finished.wait(10))
        self.assertEqual(job.session_id, SID)
        self.assertEqual(job.argv[-2:], [SID, "-"])
        return job.poll()

    def test_json_and_stderr_conflicts_fail_once_without_retry(self):
        for case in ("JSON", "STDERR", "BOTH"):
            with self.subTest(case=case):
                before = len(self.hub.jobs.items)
                result = self.run_resume(case)
                self.assertEqual(len(self.hub.jobs.items), before + 1)
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error_code"], "active_writer_conflict")
                errors = [e for e in result["events"] if e["type"] == "error"]
                self.assertEqual(len(errors), 1)
                self.assertEqual(errors[0]["code"], "active_writer_conflict")
                self.assertIn("原窗口", errors[0]["text"])
                self.assertNotIn("fixture-writer-diagnostic", json.dumps(result))
                self.assertNotIn("plugin catalog", json.dumps(result))

    def test_warnings_and_generic_resume_failure_are_not_conflicts(self):
        self.assertEqual(self.run_resume("WARNINGS")["status"], "completed")
        result = self.run_resume("OTHER")
        self.assertEqual(result["status"], "failed")
        self.assertIsNone(result["error_code"])
        self.assertNotIn("fixture-writer-diagnostic", json.dumps(result))

    def test_only_error_payloads_are_classified(self):
        for value in ({"type": "error", "message": "already has an active writer"},
                      {"id": 2, "error": {"code": -32600, "message": "thread-store conflict"}},
                      {"method": "error", "params": {"error": {"message": "thread-store conflict"}}}):
            self.assertEqual(public_events("codex", value)[0]["code"], "active_writer_conflict")
        self.assertEqual(public_events("codex", {"type": "item.completed", "item": {
            "type": "agent_message", "text": "active writer"}})[0]["type"], "message")
