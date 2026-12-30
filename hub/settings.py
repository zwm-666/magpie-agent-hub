import json
import os
import tempfile
import threading
from pathlib import Path


class HubError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def inside(path, root):
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def default_config():
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local/share")))
    return base / "magpie-agent-hub" / "settings.json"


class Settings:
    """Only local grants and paths are persisted. No prompts, messages or credentials."""

    def __init__(self, path=None):
        self.path = Path(path) if path else default_config()
        self.lock = threading.RLock()
        self.data = {"history_grants": [], "workspaces": [], "executables": {}, "roots": {},
                     "runtime_workspaces": {}}
        if self.path.exists():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise HubError("invalid_settings", "设置文件必须是 JSON 对象")
            self.data.update({k: loaded[k] for k in self.data if k in loaded})
        self.access_signature = self.signature()

    def signature(self):
        try:
            info = self.path.stat()
            return info.st_ino, info.st_size, info.st_mtime_ns
        except FileNotFoundError:
            return None

    def refresh_access(self):
        """Honor grants and revocations made by the separate local panel/MCP process."""
        with self.lock:
            signature = self.signature()
            if signature == self.access_signature:
                return
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8")) if signature else {}
                if not isinstance(loaded, dict):
                    raise ValueError("settings must be an object")
                for key, default in (("history_grants", []), ("workspaces", []), ("runtime_workspaces", {})):
                    value = loaded.get(key, default)
                    if not isinstance(value, type(default)):
                        raise ValueError("invalid access setting")
                    self.data[key] = value
                self.access_signature = signature
            except (OSError, ValueError):
                self.data["history_grants"] = []
                self.data["workspaces"] = []
                self.data["runtime_workspaces"] = {}
                raise HubError("settings_unavailable", "本地授权设置不可读，已停止授权访问")

    def save(self):
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix="settings-", suffix=".tmp", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(self.data, stream, ensure_ascii=False, indent=2)
                os.replace(name, self.path)
                self.access_signature = self.signature()
            finally:
                if os.path.exists(name):
                    os.unlink(name)

    def granted(self, agent):
        with self.lock:
            self.refresh_access()
            return agent in self.data["history_grants"]

    def grant(self, agent, allowed):
        with self.lock:
            self.refresh_access()
            items = set(self.data["history_grants"])
            if allowed:
                items.add(agent)
            else:
                items.discard(agent)
            self.data["history_grants"] = sorted(items)
            self.save()

    def add_workspace(self, path):
        p = Path(path).expanduser()
        if not p.is_absolute() or not p.is_dir():
            raise HubError("invalid_workspace", "工作目录必须是已存在的绝对目录")
        p = str(p.resolve())
        with self.lock:
            self.refresh_access()
            if p not in self.data["workspaces"]:
                self.data["workspaces"].append(p)
                self.save()
        return p

    def add_remote_workspace(self, runtime_id, path):
        with self.lock:
            self.refresh_access()
            items = self.data["runtime_workspaces"].setdefault(runtime_id, [])
            if path not in items:
                items.append(path)
                self.save()
        return path

    def workspace(self, path, runtime_id="local"):
        self.refresh_access()
        if runtime_id != "local":
            if path not in self.data["runtime_workspaces"].get(runtime_id, []):
                raise HubError("workspace_denied", "请先为此运行环境明确授权工作目录")
            return path
        p = Path(path)
        if not p.is_absolute() or not p.is_dir():
            raise HubError("invalid_workspace", "工作目录不存在或不是绝对目录")
        resolved = str(p.resolve())
        if resolved not in self.data["workspaces"]:
            raise HubError("workspace_denied", "请先在面板中明确授权这个工作目录")
        return resolved
