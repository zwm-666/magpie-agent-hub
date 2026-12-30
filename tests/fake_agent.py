"""Synthetic offline CLI. Never calls a model or reads real user files."""
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")
sys.stdin.reconfigure(encoding="utf-8")

if "--help" in sys.argv:
    print("Synthetic Codex: exec resume --json\nSynthetic Claude: --print --resume stream-json")
    sys.exit(0)
if "--version" in sys.argv:
    print("synthetic 1.0.0")
    sys.exit(0)
prompt = sys.stdin.read()
if prompt.startswith("CHECK_IMAGE"):
    from pathlib import Path
    images = [Path(arg.split("=", 1)[1]) for arg in sys.argv if arg.startswith("--image=")]
    assert len(images) == 1 and images[0].read_bytes().startswith(bytes.fromhex("89504E47"))
if prompt.startswith("SYNTHETIC_WRITER_"):
    print("WARN remote installed plugin bundle sync failed: chatgpt authentication required "
          "for remote plugin catalog; api key auth is not supported", file=sys.stderr)
    print("WARN ignoring interface.icon_small / icon_large: icon path with '..' must resolve "
          "under plugin assets/", file=sys.stderr)
    conflict = "thread-store conflict: thread synthetic already has an active writer"
    if prompt.endswith(("JSON", "BOTH")):
        print(json.dumps({"type": "turn.failed", "error": {"message": conflict}}))
    if prompt.endswith(("STDERR", "BOTH")):
        print("ERROR " + conflict, file=sys.stderr)
        print("Error: thread/resume failed (code -32600)", file=sys.stderr)
        print("fixture-writer-diagnostic", file=sys.stderr)
        sys.exit(1)
    if prompt.endswith("JSON"):
        sys.exit(0)
    if prompt.endswith("OTHER"):
        print("fixture-writer-diagnostic", file=sys.stderr)
        sys.exit(1)
if prompt == "FAIL":
    print("synthetic failure", file=sys.stderr)
    sys.exit(7)
if prompt == "WAIT":
    time.sleep(60)
if "resume" in sys.argv:
    sid = next((a for a in sys.argv if len(a) == 36), None)
else:
    sid = "11111111-1111-4111-8111-111111111111"
print(json.dumps({"type": "thread.started", "thread_id": sid}), flush=True)
print(json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "PRIVATE_SYNTHETIC"}}), flush=True)
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "合成回复：" + prompt}}, ensure_ascii=False), flush=True)
