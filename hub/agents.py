import json
import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import native
from .codex_metadata import WRITER_CODE, WRITER_HINT, writer_conflict
from .settings import HubError


NAMES = {"codex": "Codex", "claude": "Claude Code", "hermes": "Hermes",
         "gemini": "Gemini CLI", "opencode": "OpenCode", "pi": "Pi"}


def has_option(help_text, option):
    return re.search(r"(?:^|[\s,\[])" + re.escape(option) + r"(?=$|[\s,=\]])", help_text) is not None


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
        if (kind in ("error", "turn.failed") or value.get("method") == "error" or
                (kind is None and "id" in value and "error" in value)):
            detail = value.get("params") if value.get("method") == "error" else value
            detail = detail if isinstance(detail, dict) else {}
            error = detail.get("error") or {}
            if writer_conflict(detail):
                result.append({"type": "error", "code": WRITER_CODE, "text": WRITER_HINT})
            else:
                result.append({"type": "error", "text": detail.get("message") or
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
    resume_help_text: object = None

    def supports_model(self, resume=False):
        help_text = self.help_text
        if resume and self.key == "codex" and self.resume_help_text is not None:
            help_text = self.resume_help_text
        return has_option(help_text, "--model")

    def supports_option(self, option, resume=False):
        help_text = self.resume_help_text if resume else self.help_text
        return self.key == "codex" and has_option(help_text or "", option)

    def capabilities(self):
        if not self.command:
            return {"send": False, "resume": False, "stream": False}
        if self.runtime and not self.remote_python:
            return {"send": False, "resume": False, "stream": False}
        if self.key == "codex":
            ok = has_option(self.help_text, "--json")
            resume = (has_option(self.resume_help_text, "--json") if self.resume_help_text is not None
                      else "resume" in self.help_text)
            return {"send": ok, "resume": ok and resume, "stream": ok}
        if self.key == "claude":
            ok = "stream-json" in self.help_text and "--print" in self.help_text
            return {"send": ok, "resume": ok and "--resume" in self.help_text, "stream": ok}
        if self.key == "hermes":
            ok = "--query-file" in self.help_text and "stream-json" in self.help_text and "--format" in self.help_text
            return {"send": ok, "resume": ok and "--resume" in self.help_text and "--no-restore-cwd" in self.help_text, "stream": ok}
        return {"send": False, "resume": False, "stream": False}

    def send_problem(self):
        name = NAMES.get(self.key, self.key)
        if not self.command:
            return "agent_missing", name + " 在当前环境未安装或未找到可执行程序。请安装原生 CLI，或切换到已安装它的环境。"
        if self.runtime and not self.remote_python:
            return "remote_python_missing", "当前环境缺少 Python 3，请安装后重新检测。"
        if self.problem:
            return "probe_failed", self.problem + "；可使用重新检测重试。"
        if self.key not in ("codex", "claude", "hermes"):
            return "unsupported", name + " 目前只支持安装检测，尚无聊天适配器。请选择已接入的 Agent。"
        return "probe_failed", name + " 的帮助输出未确认所需发送参数，请重新检测；仍失败时在原环境检查 CLI --help。"

    def argv(self, session_id=None, cwd=None, job_token=None, model=None, effort=None, images=False):
        caps = self.capabilities()
        if not caps["send"]:
            code, reason = self.send_problem()
            raise HubError(code, reason)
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
        if model is not None and model != "":
            if not native.valid_model_id(model):
                raise HubError("invalid_model", "原生模型标识无效")
            if not self.supports_model(resume=bool(session_id)):
                raise HubError("unsupported_model", "当前 CLI 未声明 --model，不能覆盖原生模型选择")
            command += ["--model", model]
        if effort:
            if not self.supports_option("--effort", bool(session_id)):
                raise HubError("unsupported_effort", "此命令不支持选择推理强度")
            command += ["--effort", effort]
        if images and not self.supports_option("--image", bool(session_id)):
            raise HubError("unsupported_image", "此命令不支持图片附件")
        if self.runtime:
            from .remote_execution import supervised
            return supervised(self.runtime, self.remote_python, command, cwd, job_token, images=images)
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
        self.probing_enabled = probe
        self._model_cache = {}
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
                self.probe_agent(agent)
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

    def probe_agent(self, agent):
        target = agent.runtime.id + "/" + agent.key if agent.runtime else agent.key
        self._model_cache.pop(target, None)
        agent.help_text = ""
        agent.resume_help_text = ""
        agent.problem = ""
        args = ["exec", "--help"] if agent.key == "codex" else (["chat", "--help"] if agent.key == "hermes" else ["--help"])
        def run(arguments):
            command = agent.command + arguments
            if agent.runtime:
                from .remote_execution import probe_command
                command = probe_command(agent.runtime, agent.remote_python, command)
            return subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=15, shell=False,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            result = run(args)
            if result.returncode:
                hint = ((result.stdout or "") + (result.stderr or "")).lower()
                if "permission" in hint or "install.lock" in hint or "access is denied" in hint:
                    agent.problem = "CLI 帮助探测被权限或安装锁阻止，请在原环境检查安装状态"
                elif "bwrap" in hint or "namespace" in hint:
                    agent.problem = "CLI 所在环境的沙箱启动失败，请修复该环境的沙箱配置"
                else:
                    agent.problem = "CLI 帮助探测失败（退出码 %s），请在原环境检查安装或依赖" % result.returncode
                return
            agent.help_text = ((result.stdout or "") + "\n" + (result.stderr or ""))[:100000]
            if agent.key == "codex" and "resume" in agent.help_text:
                resume = run(["exec", "resume", "--help"])
                if resume.returncode == 0:
                    agent.resume_help_text = ((resume.stdout or "") + "\n" + (resume.stderr or ""))[:100000]
            if not agent.capabilities()["send"]:
                agent.problem = NAMES[agent.key] + " 的帮助输出未声明所需的非交互发送参数"
        except (OSError, subprocess.TimeoutExpired):
            agent.problem = "CLI 无法启动或帮助探测超时，请检查原环境后重新检测"

    def discover_remote(self):
        try:
            from .runtimes import discover_runtimes
            runtimes = discover_runtimes()
        except (ImportError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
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
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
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
                    self.probe_agent(agent)
                self.items[target] = agent
                root = (info.get("roots") or {}).get(key)
                if root:
                    self.remote_targets[target] = {"runtime": runtime, "agent": key, "root": root,
                                                    "python": info.get("python")}

    def models(self, key):
        if key in self._model_cache:
            return self._model_cache[key]
        agent = self.get(key)
        result = {"items": [], "current": "", "source": ""}
        if not self.probing_enabled or not agent.command or not agent.supports_model():
            return result
        if agent.key != "codex":
            return {"items": [], "current": None, "source": "unsupported"}
        try:
            if agent.runtime:
                spec = self.remote_targets.get(key) or {}
                response = agent.runtime.request({"op": "models", "agent": agent.key, "root": spec.get("root", "")})
                result = native.project_remote_models(response)
            else:
                result = native.read_models(agent.key)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, HubError):
            return result
        self._model_cache[key] = result
        return result

    def get(self, key):
        if key not in self.items:
            raise HubError("unknown_agent", "未知 Agent")
        return self.items[key]

    def describe(self):
        return [{"id": key, "agent": a.key, "name": NAMES[a.key], "installed": bool(a.command),
                 "options": {mode: [opt for opt in ("--image", "--effort", "--model")
                                    if a.supports_option(opt, mode == "resume")]
                             for mode in ("send", "resume")},
                 "runtime_id": a.runtime.id if a.runtime else "local",
                 "runtime_label": a.runtime.label if a.runtime else "本机",
                 "executable": a.command[0] if a.command else None, "capabilities": a.capabilities(),
                 "problem": a.problem or (a.send_problem()[1] if not a.capabilities()["send"] else ""),
                 "version": a.version, "history_allowed": self.settings.granted(key)}
                for key, a in self.items.items()]
