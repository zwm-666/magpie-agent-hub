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
