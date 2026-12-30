"""Codex app-server metadata client. Also shipped independently to WSL/Docker."""

import json
import os
import queue
import re
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path


WRITER_CODE = "active_writer_conflict"
WRITER_HINT = ("此会话已有其他 Codex 实例正在写入。请回到原窗口继续，"
               "或等原窗口结束并释放该会话后，再手动重试同一会话。")


def writer_conflict(value):
    if isinstance(value, dict):
        return any(writer_conflict(value.get(key)) for key in ("error", "message", "data", "code"))
    return isinstance(value, str) and bool(re.search(
        r"\b(?:thread-store conflict|active_writer_conflict|active writer)\b", value, re.I))


PIN_REASON = "未核实 Codex 的原生置顶接口，不能用排序或自定义字段代替置顶。"
ERRORS = {
    WRITER_CODE: WRITER_HINT,
    "invalid_arguments": "原生元数据参数无效，请检查对象标识和名称（1～100 个字符）。",
    "unsupported": "尚未核实此 Agent 的原生重命名及置顶接口。",
    "pin_unsupported": PIN_REASON,
    "native_unavailable": "目标环境的 Codex app-server 不可用或请求超时。",
    "native_schema": "目标 Codex 版本或原生元数据格式尚未核实，已停止操作。",
    "native_domain": "原生历史目录、CLI 或状态目录与所选环境不匹配，或路径不安全。",
    "workspace_denied": "请先为此运行环境授权原生对象所在的工作目录，且不能使用链接。",
    "native_not_found": "未找到唯一且可安全管理的原生对象，请重新检测目标环境。",
    "native_unverified": "已尝试原生写入但未确认结果，请先刷新核对，不会自动重试。",
}


class MetadataError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(ERRORS[code])


def valid_text(value, limit=4096):
    return (isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
            and not any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in value))


def valid_thread(value):
    return isinstance(value, str) and bool(re.fullmatch(
        r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", value))


def validate_change(change):
    if not isinstance(change, dict):
        raise MetadataError("invalid_arguments")
    kind, action, key = change.get("kind"), change.get("action"), change.get("id")
    field = "name" if action == "rename" else "pinned"
    if (kind not in ("project", "session") or action not in ("rename", "pin")
            or set(change) != {"kind", "action", "id", field}
            or not valid_text(key) or (kind == "session" and not valid_thread(key))
            or (action == "rename" and not valid_text(change[field], 100))
            or (action == "pin" and type(change[field]) is not bool)):
        raise MetadataError("invalid_arguments")
    if action == "pin":
        raise MetadataError("pin_unsupported")


def native_path(value):
    # Windows app-server uses verbatim drive paths. Do not convert UNC or device names.
    if (os.name == "nt" and isinstance(value, str) and value.startswith(chr(92) * 2 + "?" + chr(92))
            and value[4:5].isascii() and value[4:5].isalpha() and value[5:7] == ":" + chr(92)):
        return value[4:]
    return value


def safe_path(path, *, file=False):
    """Reject links and Windows reparse points in every component, before resolving."""
    try:
        if not path.is_absolute() or ".." in path.parts or not valid_text(str(path)):
            return False
        for part in (*reversed(path.parents), path):
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                return False
            if file and part == path:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    return False
            elif not stat.S_ISDIR(info.st_mode):
                return False
        return path.resolve(strict=True) == path
    except (OSError, RuntimeError, ValueError):
        return False


def check_home(root):
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if root != home / "sessions" or not safe_path(home):
        raise MetadataError("native_domain")
    if os.path.lexists(root) and not safe_path(root):
        raise MetadataError("native_domain")
    for path in (home / "session_index.jsonl", *home.glob("state*.sqlite*")):
        if os.path.lexists(path) and not safe_path(path, file=True):
            raise MetadataError("native_domain")
    return home


def _check(condition):
    if not condition:
        raise MetadataError("native_schema")


class AppServer:
    """One short-lived stdio connection. Never starts, resumes or interrupts a turn."""
    def __init__(self, child):
        self.child = child
        self.sequence = 0
        self.deadline = time.monotonic() + 10
        self.responses = queue.Queue(maxsize=8)
        self.conflict = threading.Event()
        self.stopped = threading.Event()
        self.readers = [threading.Thread(target=f, daemon=True)
                        for f in (self._stdout, self._stderr)]
        for reader in self.readers:
            reader.start()

    def _stdout(self):
        try:
            while not self.stopped.is_set():
                line = self.child.stdout.readline(4 * 1024 * 1024 + 1)
                if not line or len(line) > 4 * 1024 * 1024:
                    break
                self.responses.put(line, timeout=1)
        except (OSError, ValueError, queue.Full):
            pass
        finally:
            try:
                self.responses.put(None, timeout=1)
            except queue.Full:
                pass

    def _stderr(self):
        tail = ""
        try:
            while True:
                chunk = self.child.stderr.read1(4096)
                if not chunk:
                    return
                tail += chunk.decode("utf-8", "replace")
                if writer_conflict(tail):
                    self.conflict.set()
                tail = tail[-128:]
        except (OSError, ValueError):
            return

    def send(self, value):
        if self.conflict.is_set():
            raise MetadataError(WRITER_CODE)
        if time.monotonic() >= self.deadline:
            raise MetadataError("native_unavailable")
        self.child.stdin.write(json.dumps(value).encode("ascii") + b"\n")
        self.child.stdin.flush()

    def call(self, method, params):
        self.sequence += 1
        self.send({"id": self.sequence, "method": method, "params": params})
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise MetadataError("native_unavailable")
            try:
                line = self.responses.get(timeout=remaining)
            except queue.Empty:
                raise MetadataError("native_unavailable") from None
            if line is None:
                raise MetadataError("native_unavailable")
            response = json.loads(line)
            _check(isinstance(response, dict))
            if "id" not in response and isinstance(response.get("method"), str):
                if response["method"] == "error":
                    raise MetadataError(WRITER_CODE if writer_conflict(response.get("params"))
                                        else "native_unavailable")
                continue
            _check(type(response.get("id")) is int and response["id"] == self.sequence
                   and "method" not in response)
            if "error" in response:
                if writer_conflict(response["error"]):
                    raise MetadataError(WRITER_CODE)
                raise MetadataError("native_schema" if isinstance(response["error"], dict)
                                    and response["error"].get("code") == -32601 else "native_unavailable")
            _check(isinstance(response.get("result"), dict))
            return response["result"]

    def list_all(self, method, **filters):
        cursor = None
        cursors = set()
        for _ in range(100):
            result = self.call(method, dict(filters, limit=100, cursor=cursor))
            rows = result.get("data")
            _check(isinstance(rows, list) and len(rows) <= 100)
            for row in rows:
                _check(isinstance(row, dict))
                yield row
            cursor = result.get("nextCursor")
            if cursor is None:
                return
            _check(valid_text(cursor) and cursor not in cursors)
            cursors.add(cursor)
        raise MetadataError("native_schema")

    def close(self):
        self.stopped.set()
        try:
            self.child.stdin.close()
        except OSError:
            pass
        try:
            self.child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            # Only the stdio process started by this operation belongs to us.
            self.child.kill()
            self.child.wait(timeout=1)
        for reader in self.readers:
            reader.join(timeout=1)
        for stream in (self.child.stdout, self.child.stderr):
            stream.close()


@contextmanager
def connect(command, home):
    if (not isinstance(command, list) or not 1 <= len(command) <= 2
            or any(not valid_text(p) or not Path(p).is_absolute() for p in command)):
        raise MetadataError("native_unavailable")
    env = dict(os.environ, CODEX_HOME=str(home))
    env["PATH"] = str(Path(command[0]).parent) + os.pathsep + env.get("PATH", "")
    options = dict(cwd=str(home), env=env, shell=False,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    version = subprocess.run(command + ["--version"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3, **options)
    _check(version.returncode == 0 and version.stdout.strip() in (b"codex-cli 0.180.0", b"codex-cli 0.180.0-alpha.5.1"))
    child = subprocess.Popen(command + ["app-server", "--listen", "stdio://"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    server = AppServer(child)
    try:
        result = server.call("initialize", {
            "clientInfo": {"name": "magpie_agent_hub", "version": "1.0"},
            "capabilities": {"experimentalApi": True}})
        if not valid_text(result.get("codexHome")) or Path(result["codexHome"]) != home:
            raise MetadataError("native_domain")
        server.send({"method": "initialized"})
        yield server
    finally:
        server.close()
        if server.conflict.is_set():
            raise MetadataError(WRITER_CODE)
    if child.returncode != 0:
        raise MetadataError("native_unavailable")


def item(kind, key, path, name, reason=""):
    result = {"id": key, "path": path, "name": name, "can_rename": not reason,
              "rename_reason": reason, "can_pin": False, "pin_reason": PIN_REASON}
    if kind == "session":
        result["session_id"] = key
    return result


def project_roots(project):
    _check(isinstance(project, dict) and valid_text(project.get("id"))
           and (project.get("name") == "" or valid_text(project.get("name")))
           and isinstance(project.get("roots"), list))
    roots = []
    for entry in project["roots"]:
        _check(isinstance(entry, dict) and valid_text(entry.get("path")))
        roots.append(native_path(entry["path"]))
    return roots


def projects(server, workspaces, catalog=None):
    # projectId is opaque. A path must identify exactly one single-root project.
    found, ids = {}, set()
    for project in server.list_all("project/list"):
        roots = project_roots(project)
        _check(project["id"] not in ids)
        ids.add(project["id"])
        if catalog is not None and roots:
            catalog.append({"path": roots[0], "roots": roots, "project_id": project["id"], "name": project["name"]})
        for path in roots:
            if path in workspaces:
                found[path] = project if len(roots) == 1 and path not in found else None
    return found


def read_project(response, project_id, path):
    project = response.get("project")
    roots = project_roots(project)
    if project["id"] != project_id or roots != [path] or not safe_path(Path(path)):
        raise MetadataError("native_not_found")
    return item("project", path, path, project["name"])


def sessions(server, workspaces, root, key=None, sidebar=False):
    filters = {"cwd": sorted(workspaces), "useStateDbOnly": True, "modelProviders": []}
    if sidebar:
        filters.pop("cwd")
    if key is not None:
        filters["includedThreadIds"] = [key]
    found = {}
    for thread in server.list_all("thread/list", **filters):
        sid, cwd, path = thread.get("id"), native_path(thread.get("cwd")), native_path(thread.get("path"))
        state = thread.get("status")
        _check(valid_thread(sid) and sid not in found and valid_text(cwd)
               and (key is None or key == sid) and isinstance(state, dict)
               and state.get("type") in ("notLoaded", "idle", "active", "systemError")
               and type(thread.get("ephemeral")) is bool and thread.get("turns") == []
               and (thread.get("name") in (None, "") or valid_text(thread["name"])))
        if not sidebar and cwd not in workspaces:
            continue
        if (thread["ephemeral"] or not valid_text(path)
                or Path(path).suffix != ".jsonl" or root not in Path(path).parents
                or not safe_path(Path(path), file=True) or (not sidebar and not safe_path(Path(cwd)))):
            if key is not None:
                raise MetadataError("native_domain")
            continue
        code = {"active": WRITER_CODE, "systemError": "native_unavailable"}.get(state["type"])
        if sidebar and cwd not in workspaces:
            code = "workspace_denied"
        if key is not None and code:
            raise MetadataError(code)
        row = item("session", sid, cwd, thread.get("name") or "", ERRORS.get(code, ""))
        for key_name, field in (("projectId", "project_id"), ("model", "model"), ("reasoningEffort", "effort")):
            if valid_text(thread.get(key_name), 200):
                row[field] = thread[key_name]
        section = thread.get("section")
        if isinstance(section, dict) and valid_text(section.get("name"), 100) and valid_text(section.get("id")):
            row["section"] = {"id": section["id"], "name": section["name"]}
        found[sid] = (row, path)
    return found


def read_session(server, workspaces, root, key):
    match = sessions(server, workspaces, root, key).get(key)
    if not match:
        raise MetadataError("native_not_found")
    return match


def model_catalog(server):
    models = []
    for entry in server.list_all("model/list"):
        if entry.get("hidden") is not False or not valid_text(entry.get("model"), 200):
            continue
        levels = entry.get("supportedReasoningEfforts")
        levels = levels if isinstance(levels, list) else []
        models.append({"id": entry["model"], "name": entry.get("displayName"),
                       "efforts": [v.get("reasoningEffort") for v in levels if isinstance(v, dict)],
                       "default_effort": entry.get("defaultReasoningEffort")})
    return models


def snapshot(server, workspaces, root, sidebar=False):
    result = {"projects": [], "sessions": []}
    try:
        catalog = [] if sidebar else None
        allowed_projects = projects(server, workspaces, catalog)
        if sidebar:
            result["catalog"] = catalog
        for path, project in allowed_projects.items():
            if project is None:
                result["projects"].append(item("project", path, path, "", ERRORS["native_not_found"]))
            else:
                result["projects"].append(dict(item("project", path, path, project["name"]), project_id=project["id"]))
    except MetadataError as exc:
        if exc.code != "native_schema":
            raise
        result["project_reason"] = str(exc)
    try:
        result["sessions"] = [row for row, _ in sessions(server, workspaces, root, sidebar=sidebar).values()]
        if "project_reason" not in result:
            registered = {row["path"] for row in result["projects"]}
            for path in sorted({row["path"] for row in result["sessions"] if row["path"] in workspaces} - registered):
                result["projects"].append(item("project", path, path, "", ERRORS["native_not_found"]))
    except MetadataError as exc:
        if exc.code != "native_schema" or "project_reason" in result:
            raise
        result["session_reason"] = str(exc)
    try:
        result["models"] = model_catalog(server)
    except MetadataError as exc:
        if exc.code == WRITER_CODE:
            raise
    return result


def native_request(command, root, workspaces, change=None, authorize=None):
    """The sole write path, shared by local and independently shipped clients."""
    attempted = False
    try:
        if change is not None:
            validate_change(change)
        if not isinstance(workspaces, list):
            raise MetadataError("workspace_denied")
        allowed = {p for p in workspaces if valid_text(p) and safe_path(Path(p))}
        if (not allowed and (change or not authorize)) or (change and change["kind"] == "project" and change["id"] not in allowed):
            raise MetadataError("workspace_denied")
        root = Path(root)
        home = check_home(root)
        with connect(command, home) as server:
            if change is None:
                return snapshot(server, allowed, root, sidebar=authorize is not None)
            key, name = change["id"], change["name"]
            if change["kind"] == "project":
                project = projects(server, allowed).get(key)
                if not project:
                    raise MetadataError("native_not_found")
                params = {"projectId": project["id"]}
                before = read_project(server.call("project/read", params), project["id"], key)
                if before["name"] != project["name"]:
                    raise MetadataError("native_not_found")
            else:
                before, original_file = read_session(server, allowed, root, key)
            if authorize:
                authorize(before["path"])
            check_home(root)
            if not safe_path(Path(before["path"])):
                raise MetadataError("workspace_denied")
            if change["kind"] == "project":
                attempted = True
                updated = server.call("project/update", dict(params, name=name))
                _check(read_project(updated, project["id"], key)["name"] == name)
                after = read_project(server.call("project/read", params), project["id"], key)
            else:
                if not safe_path(Path(original_file), file=True):
                    raise MetadataError("native_domain")
                attempted = True
                _check(server.call("thread/name/set", {"threadId": key, "name": name}) == {})
                after, current_file = read_session(server, allowed, root, key)
                _check(current_file == original_file)
            _check(after["name"] == name and after["path"] == before["path"])
            check_home(root)
        return {"item": after, "verified": True}
    except MetadataError as exc:
        if not attempted or exc.code == WRITER_CODE:
            raise
    except (ValueError, TypeError, OSError, RuntimeError, subprocess.SubprocessError):
        pass
    raise MetadataError("native_unverified" if attempted else "native_unavailable")


def worker():
    """Standalone entry point sent to the selected WSL/Docker runtime via python -I."""
    try:
        payload = json.loads(sys.stdin.buffer.read(2 * 1024 * 1024 + 1))
        if (not isinstance(payload, dict) or payload.get("op") != "native_metadata"
                or payload.get("agent") != "codex"
                or set(payload) != {"op", "agent", "root", "command", "workspaces", "change"}):
            raise MetadataError("invalid_arguments")
        result = native_request(payload["command"], payload["root"], payload["workspaces"], payload["change"])
    except MetadataError as exc:
        result = {"code": exc.code}
    except (ValueError, TypeError, OSError):
        result = {"code": "invalid_arguments"}
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    worker()
