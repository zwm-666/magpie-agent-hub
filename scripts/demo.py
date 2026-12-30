"""Offline browser acceptance harness. Only synthetic data and the fake CLI are used."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hub.agents import Agent, Registry
from hub.service import Hub
from hub.settings import Settings
from hub.web import serve


def main():
    directory = ROOT / ".runtime/demo"
    directory.mkdir(parents=True, exist_ok=True)
    root = directory / "history"
    root.mkdir(exist_ok=True)
    sid = "11111111-1111-4111-8111-111111111111"
    rows = [
        {"type": "session_meta", "payload": {"id": sid, "cwd": str(directory.resolve())}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "合成验收：请检查本地 Agent 面板"}]}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "这是离线合成对话。没有调用真实模型，也没有读取用户历史。"}]}},
    ]
    (root / "synthetic.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows), encoding="utf-8")
    settings = Settings(directory / "settings.json")
    settings.data["roots"] = {a: str(root.resolve()) for a in ("codex", "claude", "hermes")}
    settings.data["history_grants"] = ["codex"]
    settings.add_workspace(str(directory.resolve()))
    settings.save()
    registry = Registry(settings, probe=False)
    for agent in registry.items.values():
        agent.command = []
    registry.items["codex"] = Agent("codex", [sys.executable, str(ROOT / "tests/fake_agent.py")], "resume --json")
    hub = Hub(settings, registry)
    print("OFFLINE SYNTHETIC DEMO: no real Agent requests", flush=True)
    serve(hub, open_browser=False, ready=directory / "server.json")


if __name__ == "__main__":
    main()
