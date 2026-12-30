import json
import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from .settings import HubError


NAMES = {"codex": "Codex", "claude": "Claude Code", "hermes": "Hermes",
         "gemini": "Gemini CLI", "opencode": "OpenCode", "pi": "Pi"}


def text_content(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(x.get("text", "") for x in value
                       if isinstance(x, dict) and x.get("type") in ("text", "input_text", "output_text"))
    return ""


def public_events(agent, value):
    """Whitelist public text only; never expose reasoning, thinking or tool payloads."""
    if not isinstance(value, dict):
        return []
    kind = value.get("type")
    result = []
    if agent == "codex":
        if kind == "thread.started" and value.get("thread_id"):
            result.append({"type": "session", "session_id": value["thread_id"]})
        if kind == "item.completed":
            item = value.get("item") or {}
            if (item.get("type") == "agent_message" and item.get("phase") not in ("analysis", "summary")
                    and item.get("channel") not in ("analysis", "summary")):
                result.append({"type": "message", "text": item.get("text", "")})
        if kind in ("error", "turn.failed"):
            error = value.get("error") or {}
            result.append({"type": "error", "text": value.get("message") or
                           (error.get("message") if isinstance(error, dict) else str(error)) or "Agent 请求失败"})
    elif agent == "claude":
        if value.get("session_id") and kind in ("system", "result"):
            result.append({"type": "session", "session_id": value["session_id"]})
        if kind == "stream_event":
            event = value.get("event") or {}
            delta = event.get("delta") or {}
            if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                result.append({"type": "delta", "text": delta.get("text", "")})
        if kind == "assistant":
            message = value.get("message") or {}
            text = text_content(message.get("content"))
            if text:
                result.append({"type": "message", "text": text, "snapshot": True})
        if kind == "result" and value.get("is_error"):
            result.append({"type": "error", "text": str(value.get("result") or "Claude 请求失败")})
    elif agent == "hermes":
        if value.get("session_id") and kind in ("system", "result"):
            result.append({"type": "session", "session_id": value["session_id"]})
        if kind == "text" and isinstance(value.get("text"), str):
            result.append({"type": "delta", "text": value["text"]})
        if kind == "result":
            if value.get("text"):
                result.append({"type": "message", "text": value["text"], "snapshot": True})
            if value.get("exit_code") or value.get("error"):
                result.append({"type": "error", "text": str(value.get("error") or "Hermes 请求失败")})
    return result


@dataclass
class Agent:
    key: str
    command: list
    help_text: str = ""
    problem: str = ""
    version: str = ""
    runtime: object = None
    remote_python: str = ""

    def capabilities(self):
        if not self.command:
            return {"send": False, "resume": False, "stream": False}
        if self.runtime and not self.remote_python:
            return {"send": False, "resume": False, "stream": False}
        if self.key == "codex":
            ok = "--json" in self.help_text and "resume" in self.help_text
            return {"send": ok, "resume": ok, "stream": ok}
        if self.key == "claude":
            ok = "stream-json" in self.help_text and "--print" in self.help_text
            return {"send": ok, "resume": ok and "--resume" in self.help_text, "stream": ok}
        if self.key == "hermes":
            ok = "--query-file" in self.help_text and "stream-json" in self.help_text and "--format" in self.help_text
            return {"send": ok, "resume": ok and "--resume" in self.help_text and "--no-restore-cwd" in self.help_text, "stream": ok}
        return {"send": False, "resume": False, "stream": False}

    def argv(self, session_id=None, cwd=None, job_token=None):
        caps = self.capabilities()
        if not caps["send"]:
            raise HubError("unsupported", "此 Agent 的当前安装版本尚无已核实的发送接口")
        if session_id:
            if self.key == "hermes":
                if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}", session_id):
                    raise HubError("invalid_session", "Hermes 会话 ID 格式无效")
            else:
                try:
                    uuid.UUID(session_id)
                except (ValueError, TypeError, AttributeError):
                    raise HubError("invalid_session", "该 Agent 续聊要求完整 UUID 会话 ID")
            if not caps["resume"]:
                raise HubError("unsupported_resume", "当前版本不支持续聊")
        if self.key == "codex":
            base = self.command + (["-C", cwd] if cwd else []) + ["exec"]
            command = base + (["resume", "--json", "--skip-git-repo-check", session_id, "-"] if session_id else
                              ["--json", "--skip-git-repo-check", "-"])
        elif self.key == "claude":
            command = self.command + ["--print", "--output-format", "stream-json", "--verbose",
                                      "--include-partial-messages"] + (["--resume", session_id] if session_id else [])
        elif self.key == "hermes":
            command = self.command + ["chat", "--query-file", "-", "--format", "stream-json"]
            if session_id:
                command += ["--resume", session_id]
                if "--no-restore-cwd" in self.help_text:
                    command += ["--no-restore-cwd"]
        else:
            raise HubError("unsupported", "尚未支持这个 Agent")
        if self.runtime:
            from .remote_execution import supervised
            return supervised(self.runtime, self.remote_python, command, cwd, job_token)
        return command


def resolve_command(value, key):
    """Resolve native executables or known npm JS entries; never execute .cmd/.bat."""
    if not value:
        return []
    p = Path(value)
    if not p.is_file():
        return []
    p = p.resolve()
    if p.suffix.lower() in (".cmd", ".bat", ".ps1"):
        known = {"codex": "@openai/codex/bin/codex.js", "claude": "@anthropic-ai/claude-code/cli.js"}
        js = p.parent / "node_modules" / known.get(key, "__unsupported__")
        node = shutil.which("node")
        return [str(Path(node).resolve()), str(js.resolve())] if node and js.is_file() else []
    if p.suffix.lower() in (".js", ".mjs"):
        node = shutil.which("node")
        return [str(Path(node).resolve()), str(p)] if node else []
    return [str(p)]


class Registry:
    def __init__(self, settings, probe=True, include_runtimes=True):
        self.settings = settings
        self.items = {}
        self.runtimes = {}
        self.remote_targets = {}
        self.runtime_errors = []
        self.magpie = resolve_command(shutil.which("magpie.com") or shutil.which("magpie"), "magpie")
        for key in NAMES:
            value = settings.data["executables"].get(key) or shutil.which(key)
            if not value and key == "claude":
                p = Path.home() / ".local/bin/claude.exe"
                value = str(p) if p.is_file() else None
            agent = Agent(key, resolve_command(value, key))
            if probe and agent.command and key in ("codex", "claude", "hermes"):
                try:
                    args = ["exec", "--help"] if key == "codex" else (["chat", "--help"] if key == "hermes" else ["--help"])
                    result = subprocess.run(agent.command + args, capture_output=True, text=True,
                                            encoding="utf-8", errors="replace", timeout=12, shell=False,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if result.returncode == 0:
                        agent.help_text = result.stdout[:100000]
                    else:
                        agent.problem = "CLI 帮助探测失败；发送已禁用"
                except (OSError, subprocess.TimeoutExpired):
                    agent.problem = "CLI 无法启动或帮助探测超时；发送已禁用"
                try:
                    version = subprocess.run(agent.command + ["--version"], capture_output=True,
                                             text=True, encoding="utf-8", errors="replace", timeout=8,
                                             shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if version.returncode == 0:
                        agent.version = version.stdout.strip().splitlines()[0][:120] if version.stdout.strip() else ""
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self.items[key] = agent
        if probe and include_runtimes:
            self.discover_remote()

    def discover_remote(self):
        try:
            from .runtimes import discover_runtimes
            runtimes = discover_runtimes()
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            self.runtime_errors.append(str(exc)[:300])
            return
        for runtime in runtimes:
            if runtime.kind == "docker":
                try:
                    result = subprocess.run(runtime.prefix[:-2] + ["inspect", "--format", "{{.Name}}", runtime.prefix[-1]],
                                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                                            timeout=8, shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if result.returncode == 0 and result.stdout.strip():
                        runtime.label = "Docker · " + result.stdout.strip().lstrip("/")[:120]
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self.runtimes[runtime.id] = runtime
            try:
                info = runtime.probe()
            except (OSError, ValueError, RuntimeError) as exc:
                self.runtime_errors.append(runtime.label + ": " + str(exc)[:300])
                continue
            for key in NAMES:
                executable = (info.get("executables") or {}).get(key)
                target = runtime.id + "/" + key
                command = [executable] if executable else []
                if executable and executable.endswith((".js", ".mjs")) and info.get("node"):
                    command = [info["node"], executable]
                agent = Agent(key, command, runtime=runtime,
                              remote_python=info.get("python") or "")
                if executable and not agent.remote_python:
                    agent.problem = "已检测到 CLI，但此环境缺少 Python 3；发送与历史读取暂不可用"
                if agent.command and agent.remote_python and key in ("codex", "claude", "hermes"):
                    try:
                        from .remote_execution import probe_command
                        args = ["exec", "--help"] if key == "codex" else (["chat", "--help"] if key == "hermes" else ["--help"])
                        result = subprocess.run(probe_command(runtime, agent.remote_python, agent.command + args), capture_output=True,
                                                text=True, encoding="utf-8", errors="replace", timeout=15,
                                                shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        if result.returncode == 0:
                            agent.help_text = result.stdout[:100000]
                        else:
                            agent.problem = "此环境中的 CLI 帮助探测失败"
                    except (OSError, subprocess.TimeoutExpired):
                        agent.problem = "此环境中的 CLI 无法启动或探测超时"
                self.items[target] = agent
                root = (info.get("roots") or {}).get(key)
                if root:
                    self.remote_targets[target] = {"runtime": runtime, "agent": key, "root": root,
                                                    "python": info.get("python")}

    def get(self, key):
        if key not in self.items:
            raise HubError("unknown_agent", "未知 Agent")
        return self.items[key]

    def describe(self):
        return [{"id": key, "agent": a.key, "name": NAMES[a.key], "installed": bool(a.command),
                 "runtime_id": a.runtime.id if a.runtime else "local",
                 "runtime_label": a.runtime.label if a.runtime else "本机",
                 "executable": a.command[0] if a.command else None, "capabilities": a.capabilities(),
                 "problem": a.problem, "version": a.version, "history_allowed": self.settings.granted(key)}
                for key, a in self.items.items()]
