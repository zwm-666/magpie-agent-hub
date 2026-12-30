"""Actual Docker transport acceptance with synthetic history and a fake Agent only."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hub.service import Hub
from hub.settings import Settings


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="codex-magpie-work")
    parser.add_argument("--source", default="/project/agent-hub-direct-20261229")
    args = parser.parse_args()
    settings = Settings(ROOT / ".runtime/transport-settings.json")
    hub = Hub(settings)
    try:
        candidates = [r for r in hub.registry.runtimes.values() if r.kind == "docker" and args.label in r.label]
        if len(candidates) != 1:
            raise RuntimeError("Expected exactly one matching running Docker container")
        runtime = candidates[0]
        target = runtime.id + "/codex"
        spec = hub.registry.remote_targets[target]
        python = spec["python"]
        fixture = args.source + "/.runtime/transport-fixture/codex/sessions"
        code = ("from pathlib import Path; import json; p=Path(__import__('sys').argv[1]); p.mkdir(parents=True,exist_ok=True); "
                "rows=[{'type':'session_meta','payload':{'id':'11111111-1111-4111-8111-111111111111','cwd':str(p)}},"
                "{'type':'response_item','payload':{'type':'message','role':'user','content':[{'type':'input_text','text':'synthetic transport history'}]}},"
                "{'type':'response_item','payload':{'type':'message','role':'assistant','phase':'analysis','content':[{'type':'output_text','text':'PRIVATE_SYNTHETIC'}]}}]; "
                "(p/'fixture.jsonl').write_text(chr(10).join(json.dumps(x) for x in rows)+chr(10),encoding='utf-8'); "
                "(p.parent/'session_index.jsonl').write_text(json.dumps({'id':rows[0]['payload']['id'],'thread_name':'Synthetic native title'})+chr(10),encoding='utf-8'); "
                "(p.parent/'models_cache.json').write_text(json.dumps({'models':[{'slug':'synthetic-native','display_name':'Synthetic Native'}]}),encoding='utf-8')")
        subprocess.run(runtime.wrap([python, "-c", code, fixture]), check=True, timeout=15)
        spec["root"] = fixture
        hub.history.roots[target] = fixture
        settings.grant(target, True)
        sessions = hub.history.sessions(target)
        assert sessions["total"] == 1, sessions
        assert sessions["items"][0]["title"] == "Synthetic native title", sessions
        assert hub.history.metadata_paths(target) == [fixture.rsplit("/", 1)[0] + "/session_index.jsonl"]
        content = hub.history.read(sessions["items"][0]["id"])
        assert len(content["items"]) == 1 and "PRIVATE" not in json.dumps(content)
        print("PASS: Docker synthetic history / permission-bound target / private-text filter", flush=True)
        # Replace only this in-memory adapter with the synthetic executable. No real Agent request.
        agent = hub.registry.get(target)
        agent.command = [python, args.source + "/tests/fake_agent.py"]
        agent.help_text = "exec resume --json --model --image"
        agent.resume_help_text = "--json --model --image"
        hub.registry._model_cache.pop(target, None)
        assert hub.registry.models(target)["items"] == [{"id": "synthetic-native", "name": "Synthetic Native"}]
        print("PASS: standalone Docker worker / native title / native model projection", flush=True)
        hub.add_workspace(fixture, runtime.id)
        def request(text, sid=None):
            files = [{"name": "a.png", "data": "iVBORw0KGgo="}] if text == "CHECK_IMAGE" else []
            result = hub.jobs.start(target, text, fixture, sid, "synthetic-native", attachments=files)
            job = hub.jobs.get(result["job_id"])
            if not job.finished.wait(30):
                job.cancel()
                raise RuntimeError("Synthetic Docker turn timed out")
            assert job.status == "completed", job.poll()
            expected = "合成回复：" + text
            assert any(e.get("text") == expected for e in job.poll()["events"]), job.poll()
            return job
        first = request("Docker 中文发送 🌱")
        request("Docker 续聊", first.session_id)
        request("CHECK_IMAGE", first.session_id)
        print("PASS: image delivered via stdin to target-only temporary file", flush=True)
        print("PASS: real docker exec stdin / JSONL / Unicode / native session ID continuation", flush=True)
        result = hub.jobs.start(target, "WAIT", fixture)
        job = hub.jobs.get(result["job_id"])
        deadline = time.monotonic() + 10
        while job.process is None and time.monotonic() < deadline:
            time.sleep(.02)
        # Allow the transport to start before exercising the remote cancellation handshake.
        time.sleep(.3)
        reply = job.cancel()
        assert reply["accepted"] and reply["confirmed"], reply
        assert job.finished.wait(15), job.poll()
        assert job.status == "cancelled", job.poll()
        print("PASS: remote cancellation acknowledged; owned process group stopped", flush=True)
        print("No real model request or real user history was used.", flush=True)
    finally:
        hub.close()


if __name__ == "__main__":
    main()
