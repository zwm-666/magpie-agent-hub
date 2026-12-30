import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from hub.remote_execution import CANCEL, RUNNER, CLEANUP


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux process-group supervision requires Linux")
class RemoteExecutionTests(unittest.TestCase):
    def test_unicode_stdin_and_argv_are_data(self):
        prompt = "你好 & $(touch HACKED)\n第二行🌱"
        command = [sys.executable, "-c", "import sys,json; print(json.dumps({'text':sys.stdin.read()}))"]
        token = secrets.token_hex(16)
        result = subprocess.run([sys.executable, "-c", RUNNER, json.dumps(command), token],
                                input=prompt.encode("utf-8"), capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["text"], prompt)
        subprocess.run([sys.executable, "-c", CLEANUP, token], check=True, timeout=5)

    def test_cancel_stops_owned_remote_process_group(self):
        code = ("import subprocess,sys,os,json,time; "
                "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
                "print(json.dumps({'parent':os.getpid(),'child':p.pid}),flush=True);time.sleep(60)")
        token = secrets.token_hex(16)
        process = subprocess.Popen([sys.executable, "-c", RUNNER,
                                    json.dumps([sys.executable, "-c", code]), token],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            process.stdin.close()
            pids = json.loads(process.stdout.readline())
            result = subprocess.run([sys.executable, "-c", CANCEL, token], capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            process.wait(timeout=10)
            for pid in pids.values():
                try:
                    with open("/proc/%d/stat" % pid) as stream:
                        state = stream.read().rsplit(")", 1)[1].split()[0]
                    self.assertIn(state, ("Z", "X"), "owned process is still running")
                except FileNotFoundError:
                    pass
        finally:
            if process.poll() is None:
                subprocess.run([sys.executable, "-c", CANCEL, token], capture_output=True, timeout=10)
                process.kill()
            process.wait(timeout=5)
            process.stdout.close()
            process.stderr.close()
            subprocess.run([sys.executable, "-c", CLEANUP, token], check=True, timeout=5)

    def test_invalid_token_cannot_select_other_process(self):
        result = subprocess.run([sys.executable, "-c", CANCEL, "../arbitrary"], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)

    def test_natural_parent_exit_does_not_leave_owned_child_running(self):
        code = ("import subprocess,sys,json; "
                "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); "
                "print(json.dumps({'child':p.pid}),flush=True)")
        token = secrets.token_hex(16)
        try:
            result = subprocess.run([sys.executable, "-c", RUNNER,
                                     json.dumps([sys.executable, "-c", code]), token],
                                    input=b"", capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            pid = json.loads(result.stdout)["child"]
            try:
                state = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
                self.assertIn(state, ("Z", "X"))
            except FileNotFoundError:
                pass
        finally:
            subprocess.run([sys.executable, "-c", CLEANUP, token], check=True, timeout=5)

    def test_negative_ack_preserves_cancel_marker_and_evidence(self):
        base = Path(tempfile.gettempdir()) / ("magpie-agent-hub-" + str(os.getuid()))
        base.mkdir(mode=0o700, exist_ok=True)
        token = secrets.token_hex(16)
        marker = base / (token + ".cancel")
        done = base / (token + ".done")
        try:
            for path, content in ((marker, ""), (done, '{"confirmed":false}')):
                fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as stream:
                    stream.write(content)
            cancelled = subprocess.run([sys.executable, "-c", CANCEL, token], capture_output=True, timeout=5)
            cleanup = subprocess.run([sys.executable, "-c", CLEANUP, token], capture_output=True, timeout=5)
            self.assertEqual(cancelled.returncode, 2)
            self.assertEqual(cleanup.returncode, 2)
            self.assertTrue(marker.is_file())
            self.assertTrue(done.is_file())
        finally:
            marker.unlink(missing_ok=True)
            done.unlink(missing_ok=True)
            try:
                base.rmdir()
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
