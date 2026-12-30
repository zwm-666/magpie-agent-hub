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

    def status(self):
        return {"agents": self.registry.describe(), "workspaces": self.settings.data["workspaces"],
                "runtimes": [{"id": "local", "label": "本机", "kind": "local"}] +
                            [{"id": r.id, "label": r.label, "kind": r.kind} for r in self.registry.runtimes.values()],
                "workspace_by_runtime": dict(self.settings.data["runtime_workspaces"], local=self.settings.data["workspaces"]),
                "runtime_errors": self.registry.runtime_errors,
                "history_roots": {k: str(v) for k, v in self.history.roots.items()},
                "magpie": self.registry.magpie[0] if self.registry.magpie else None,
                "mode": "local-cli", "model_gateway": False}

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
                                   args.get("session_id"))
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
