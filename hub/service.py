from pathlib import Path

from .agents import NAMES, Registry
from .history import History
from .jobs import Jobs
from .settings import HubError


def page(args):
    try:
        offset, limit = int(args.get("offset", 0)), int(args.get("limit", 100))
    except (ValueError, TypeError):
        raise HubError("invalid_page", "分页参数必须是整数")
    if offset < 0 or not 1 <= limit <= 200:
        raise HubError("invalid_page", "offset 必须非负，limit 必须介于 1～200")
    return offset, limit


class Hub:
    def __init__(self, settings, registry=None):
        self.settings = settings
        self.registry = registry or Registry(settings)
        self.history = History(settings, self.registry)
        self.jobs = Jobs(self.registry, settings, self.history)

    def metadata_status(self, history=None):
        history = history or self.history
        paths = {}
        for key in history.roots:
            try:
                paths[key] = history.metadata_paths(key)
            except (HubError, OSError, ValueError, RuntimeError):
                # A missing remote dependency must not hide otherwise usable targets.
                paths[key] = []
        return paths

    def status(self):
        # Keep one generation of targets throughout a request. Remote probes
        # can take time, so release the refresh lock before doing any I/O.
        with self.jobs.lock:
            registry, history = self.registry, self.history
        return {"agents": registry.describe(), "workspaces": self.settings.data["workspaces"],
                "runtimes": [{"id": "local", "label": "本机", "kind": "local"}] +
                            [{"id": r.id, "label": r.label, "kind": r.kind} for r in registry.runtimes.values()],
                "workspace_by_runtime": dict(self.settings.data["runtime_workspaces"], local=self.settings.data["workspaces"]),
                "runtime_errors": registry.runtime_errors,
                "history_roots": {k: str(v) for k, v in history.roots.items()},
                "history_metadata_paths": self.metadata_status(history),
                "models_by_agent": {k: registry.models(k) for k in registry.items},
                "magpie": registry.magpie[0] if registry.magpie else None,
                "mode": "local-cli", "model_gateway": False}

    def refresh(self):
        with self.jobs.lock:
            if any(not job.finished.is_set() for job in self.jobs.items.values()):
                raise HubError("busy", "请先等待或停止当前任务，再重新检测运行环境")
        registry = Registry(self.settings)
        history = History(self.settings, registry)
        with self.jobs.lock:
            if any(not job.finished.is_set() for job in self.jobs.items.values()):
                raise HubError("busy", "有任务正在运行，本次检测结果未替换现有连接")
            self.registry, self.history = registry, history
            self.jobs.registry, self.jobs.history = registry, history
        return self.status()

    def add_workspace(self, path, runtime_id="local"):
        if runtime_id == "local":
            return self.settings.add_workspace(path)
        runtime = self.registry.runtimes.get(runtime_id)
        if not runtime:
            raise HubError("unknown_runtime", "运行环境不存在或当前未运行")
        try:
            result = runtime.request({"op": "workspace", "path": path})
            return self.settings.add_remote_workspace(runtime_id, result["path"])
        except (ValueError, RuntimeError, OSError) as exc:
            raise HubError("invalid_workspace", str(exc)[:500])

    def call(self, name, args):
        if not isinstance(args, dict):
            raise HubError("invalid_arguments", "参数必须是 JSON 对象")
        if name == "agents_list":
            return self.status()
        if name == "sessions_list":
            return self.history.sessions(args.get("agent"), *page(args))
        if name == "session_read":
            return self.history.read(str(args.get("session", "")), *page(args))
        if name == "message_send":
            return self.jobs.start(args.get("agent"), args.get("message"), args.get("workspace", ""),
                                   args.get("session_id"), args.get("model"))
        if name == "job_poll":
            try:
                after = int(args.get("after", 0))
            except (ValueError, TypeError):
                raise HubError("invalid_cursor", "事件游标必须是整数")
            return self.jobs.get(args.get("job_id")).poll(max(0, after))
        if name == "job_cancel":
            job = self.jobs.get(args.get("job_id"))
            return job.cancel()
        raise HubError("unknown_tool", "未知工具")

    def close(self):
        self.jobs.close()
