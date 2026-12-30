"""Local WSL and Docker runtime discovery and isolated Python workers."""

import base64
import json
import re
import shutil
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


AGENTS = ("codex", "claude", "hermes", "gemini", "opencode", "pi")
_MAX_META_OUTPUT = 64 * 1024
_MAX_WORKER_OUTPUT = 16 * 1024 * 1024
_WORKER_TIMEOUT = 20
_ABS_REMOTE_PATH = re.compile(r"^/[^\x00]*$")

# This script is fixed. Runtime names, paths, and user input are never copied into it.
_PROBE_SCRIPT = r'''
set +e
_magpie_abs() {
    case "$1" in
        /*) printf '%s' "$1" ;;
        *) printf '%s/%s' "$PWD" "$1" ;;
    esac
}
printf '__MAGPIE_HOME__%s\n' "$HOME"
printf '__MAGPIE_PYTHON__'
command -v python3 2>/dev/null
printf '\n'
for _magpie_agent in codex claude hermes gemini opencode pi; do
    printf '__MAGPIE_EXEC__%s=' "$_magpie_agent"
    command -v "$_magpie_agent" 2>/dev/null
    printf '\n'
done
printf '__MAGPIE_NODE__'
command -v node 2>/dev/null
printf '\n'
if [ -f /opt/codex/bin/codex.js ] && [ -r /opt/codex/bin/codex.js ]; then
    printf '__MAGPIE_KNOWN_EXEC__codex=/opt/codex/bin/codex.js\n'
fi
for _magpie_dir in "$HOME/.local/bin" "$HOME/.npm-global/bin" "$HOME"/.nvm/versions/node/*/bin; do
    if [ -d "$_magpie_dir" ]; then PATH="$_magpie_dir:$PATH"; fi
done
for _magpie_agent in codex claude hermes gemini opencode pi; do
    printf '__MAGPIE_KNOWN_EXEC__%s=' "$_magpie_agent"
    command -v "$_magpie_agent" 2>/dev/null
    printf '\n'
done
if [ -n "$CODEX_HOME" ]; then _magpie_codex_home="$CODEX_HOME"; else _magpie_codex_home="$HOME/.codex"; fi
if [ -n "$CLAUDE_CONFIG_DIR" ]; then _magpie_claude_home="$CLAUDE_CONFIG_DIR"; else _magpie_claude_home="$HOME/.claude"; fi
if [ -n "$HERMES_HOME" ]; then _magpie_hermes_home="$HERMES_HOME"; else _magpie_hermes_home="$HOME/.hermes"; fi
printf '__MAGPIE_ROOT__codex=%s\n' "$(_magpie_abs "$_magpie_codex_home")/sessions"
printf '__MAGPIE_ROOT__claude=%s\n' "$(_magpie_abs "$_magpie_claude_home")/projects"
printf '__MAGPIE_ROOT__hermes=%s\n' "$(_magpie_abs "$_magpie_hermes_home")"
'''


def _flags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(argv, input_data=None, timeout=10, max_output=_MAX_META_OUTPUT):
    try:
        result = subprocess.run(list(argv), input=input_data, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=timeout, shell=False,
                                creationflags=_flags())
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("运行环境命令无法启动或超时") from exc
    stdout = result.stdout or b""
    stderr = result.stderr or b""
    if isinstance(stdout, str):
        stdout = stdout.encode("utf-8", "replace")
    if isinstance(stderr, str):
        stderr = stderr.encode("utf-8", "replace")
    if len(stdout) > max_output or len(stderr) > max_output:
        raise RuntimeError("运行环境输出过大")
    return int(getattr(result, "returncode", 1)), stdout, stderr


def _decode(data):
    if not data:
        return ""
    if b"\x00" in data[:32]:
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", "replace")


def _remote_abs(value):
    value = str(value or "").strip().rstrip("\r")
    return value if _ABS_REMOTE_PATH.fullmatch(value) else ""


def _command_path(*names):
    for name in names:
        value = shutil.which(name)
        if value:
            return value
    return ""


@dataclass
class Runtime:
    id: str
    label: str
    kind: str
    prefix: list

    def __post_init__(self):
        if self.kind not in ("wsl", "docker"):
            raise ValueError("运行环境类型不受支持")
        if not isinstance(self.prefix, (list, tuple)) or not self.prefix:
            raise ValueError("运行环境命令前缀无效")
        self.prefix = list(self.prefix)

    def wrap(self, argv, interactive=False, cwd=None):
        if not isinstance(argv, (list, tuple)) or not all(isinstance(x, str) for x in argv):
            raise ValueError("远端命令必须是字符串参数数组")
        if any("\x00" in x for x in argv):
            raise ValueError("远端命令参数不能包含空字符")
        if cwd is not None:
            if not isinstance(cwd, str) or not _ABS_REMOTE_PATH.fullmatch(cwd):
                raise ValueError("远端 cwd 必须是绝对路径")
            if "\x00" in cwd:
                raise ValueError("远端 cwd 不能包含空字符")
        if self.kind == "wsl":
            command = list(self.prefix)
            if cwd is not None:
                command.extend(["--cd", cwd])
            command.append("--exec")
            command.extend(argv)
            return command
        if len(self.prefix) < 3 or self.prefix[-2] != "exec":
            raise ValueError("Docker 运行环境前缀无效")
        command = list(self.prefix[:-1])
        if interactive:
            command.append("-i")
        if cwd is not None:
            command.extend(["--workdir", cwd])
        command.append(self.prefix[-1])
        command.extend(argv)
        return command

    def probe(self):
        code, stdout, _ = _run(self.wrap(["sh", "-c", _PROBE_SCRIPT]),
                               timeout=10, max_output=_MAX_META_OUTPUT)
        if code != 0:
            raise RuntimeError("运行环境路径探测失败")
        values = {"home": "", "python": "", "node": "",
                  "executables": {key: "" for key in AGENTS},
                  "roots": {"codex": "", "claude": "", "hermes": ""}}
        for raw in _decode(stdout).splitlines():
            line = raw.rstrip("\r")
            if line.startswith("__MAGPIE_HOME__"):
                values["home"] = _remote_abs(line[len("__MAGPIE_HOME__"):])
            elif line.startswith("__MAGPIE_PYTHON__"):
                values["python"] = _remote_abs(line[len("__MAGPIE_PYTHON__"):])
            elif line.startswith("__MAGPIE_NODE__"):
                values["node"] = _remote_abs(line[len("__MAGPIE_NODE__"):])
            elif line.startswith("__MAGPIE_EXEC__") and "=" in line:
                key, path = line[len("__MAGPIE_EXEC__"):].split("=", 1)
                if key in values["executables"]:
                    values["executables"][key] = _remote_abs(path)
            elif line.startswith("__MAGPIE_KNOWN_EXEC__") and "=" in line:
                key, path = line[len("__MAGPIE_KNOWN_EXEC__"):].split("=", 1)
                if key in values["executables"] and not values["executables"][key]:
                    values["executables"][key] = _remote_abs(path)
            elif line.startswith("__MAGPIE_ROOT__") and "=" in line:
                key, path = line[len("__MAGPIE_ROOT__"):].split("=", 1)
                if key in values["roots"]:
                    values["roots"][key] = _remote_abs(path)
        return values

    def request(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("远端请求必须是 JSON 对象")
        op = payload.get("op")
        if op not in ("sessions", "read", "workspace", "models", "metadata_paths", "native_metadata"):
            raise ValueError("远端操作不受支持")
        if op in ("sessions", "read", "models", "metadata_paths", "native_metadata"):
            if payload.get("agent") not in ("codex", "claude", "hermes"):
                raise ValueError("远端历史 Agent 不受支持")
            root = payload.get("root")
            if not isinstance(root, str) or not _ABS_REMOTE_PATH.fullmatch(root):
                raise ValueError("远端历史 root 必须是绝对路径")
            if op == "read" and (not isinstance(payload.get("session_id"), str) or
                                   not payload.get("session_id")):
                raise ValueError("缺少远端 session_id")
        if op == "workspace":
            if not isinstance(payload.get("path"), str) or not _ABS_REMOTE_PATH.fullmatch(payload["path"]):
                raise ValueError("远端工作目录必须是绝对路径")
        info = self.probe()
        python = info.get("python")
        if not python:
            raise RuntimeError("此运行环境缺少 python3，无法读取远端数据")
        try:
            if op == "native_metadata":
                from . import codex_metadata as worker
                executable = info["executables"].get("codex")
                command = [executable] if executable else []
                if executable and executable.endswith((".js", ".mjs")):
                    command = [info["node"], executable] if info.get("node") else []
                if (payload["agent"] != "codex" or payload["root"] != info["roots"].get("codex")
                        or not command or command != payload.get("command")):
                    return {"code": "native_domain"}
            else:
                from . import remote_worker as worker
            source = Path(worker.__file__).read_text(encoding="utf-8")
        except (OSError, ImportError) as exc:
            raise RuntimeError("远端 worker 不可用") from exc
        packed = base64.b64encode(zlib.compress(source.encode("utf-8"), 9)).decode("ascii")
        bootstrap = "import base64,zlib;exec(zlib.decompress(base64.b64decode('" + packed + "')))"
        if len(bootstrap.encode("ascii")) >= 15 * 1024:
            raise RuntimeError("远端 worker bootstrap 超过命令行限制")
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if op == "native_metadata" and len(data) > 2 * 1024 * 1024:
            raise ValueError("原生元数据请求过大")
        command = [python, "-I"] if op == "native_metadata" else [python]
        code, stdout, stderr = _run(self.wrap(command + ["-c", bootstrap], interactive=True), input_data=data,
                                    timeout=_WORKER_TIMEOUT, max_output=_MAX_WORKER_OUTPUT)
        if code != 0:
            if op == "native_metadata":
                raise RuntimeError("远端原生元数据操作未确认")
            detail = _decode(stderr).strip()[:500]
            raise RuntimeError(detail or "远端 worker 执行失败")
        try:
            result = json.loads(_decode(stdout))
        except (ValueError, UnicodeError) as exc:
            raise RuntimeError("远端 worker 返回了无效 JSON") from exc
        if not isinstance(result, dict):
            raise RuntimeError("远端 worker 返回格式无效")
        if op == "native_metadata":
            return result
        if result.get("error"):
            raise RuntimeError(str(result["error"])[:500])
        if op == "workspace":
            if not isinstance(result.get("path"), str) or not _ABS_REMOTE_PATH.fullmatch(result["path"]):
                raise RuntimeError("远端 worker 返回的工作目录无效")
            return result
        if op == "models":
            if not isinstance(result.get("items"), list) or (result.get("current") is not None and not isinstance(result.get("current"), str)):
                raise RuntimeError("远端 worker 返回的原生模型列表无效")
            return result
        if op == "metadata_paths":
            if not isinstance(result.get("paths"), list) or any(not isinstance(p, str) or not _ABS_REMOTE_PATH.fullmatch(p) for p in result["paths"]):
                raise RuntimeError("远端 worker 返回的原生元数据路径无效")
            return result
        if not {"items", "total", "offset", "limit"}.issubset(result):
            raise RuntimeError("远端 worker 缺少分页结果")
        return result


def _list_output(command, args):
    try:
        code, stdout, _ = _run([command] + list(args), timeout=8, max_output=_MAX_META_OUTPUT)
    except RuntimeError:
        return []
    if code != 0:
        return []
    result = []
    for line in _decode(stdout).splitlines():
        line = line.strip().rstrip("\r")
        if line and line not in result:
            result.append(line)
    return result


def _docker_local_context(command):
    try:
        code, stdout, _ = _run([command, "context", "show"], timeout=8, max_output=4096)
        if code != 0:
            return ""
        context = _decode(stdout).strip()
        if not context or "\x00" in context or "\n" in context or "\r" in context:
            return ""
        code, stdout, _ = _run([command, "context", "inspect", context,
                                "--format", "{{.Endpoints.docker.Host}}"],
                               timeout=8, max_output=4096)
        if code != 0:
            return ""
        endpoint = _decode(stdout).strip()
        parsed = urlsplit(endpoint)
        if parsed.scheme in ("unix", "npipe"):
            return context
        if parsed.scheme in ("tcp", "http") and parsed.hostname in ("localhost", "127.0.0.1", "::1"):
            return context
    except RuntimeError:
        pass
    return ""


def discover_runtimes():
    found = []
    wsl = _command_path("wsl.exe", "wsl")
    if wsl:
        for distro in _list_output(wsl, ["--list", "--running", "--quiet"]):
            if "\x00" in distro or distro.startswith("-"):
                continue
            if distro.lower() in {"docker-desktop", "docker-desktop-data"}:
                continue
            found.append(Runtime("wsl:" + distro, "WSL · " + distro, "wsl",
                                 [wsl, "--distribution", distro]))
    docker = _command_path("docker.exe", "docker")
    context = _docker_local_context(docker) if docker else ""
    if docker and context:
        for container_id in _list_output(docker, ["--context", context, "ps", "--no-trunc",
                                                  "--format", "{{.ID}}"]):
            if not re.fullmatch(r"[0-9a-fA-F]{12,64}", container_id):
                continue
            found.append(Runtime("docker:" + container_id, "Docker · " + container_id, "docker",
                                 [docker, "--context", context, "exec", container_id]))
    return found
