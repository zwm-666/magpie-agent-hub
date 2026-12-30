from pathlib import Path

from . import native, sidebar
from .agents import NAMES, Registry
from .codex_metadata import WRITER_CODE, WRITER_HINT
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

    def status(self, include_native=True):
        # Keep one generation of targets throughout a request. Remote probes
        # can take time, so release the refresh lock before doing any I/O.
        with self.jobs.lock:
            registry, history = self.registry, self.history
        desktop = {}
        if include_native and self.settings.granted("codex") and "codex" in history.roots:
            desktop = sidebar.desktop(history.roots["codex"])
            if not self.settings.granted("codex"):
                desktop = {}
        return {"desktop_sidebar": desktop, "agents": registry.describe(), "workspaces": self.settings.data["workspaces"],
                "runtimes": [{"id": "local", "label": "本机", "kind": "local"}] +
                            [{"id": r.id, "label": r.label, "kind": r.kind} for r in registry.runtimes.values()],
                "workspace_by_runtime": dict(self.settings.data["runtime_workspaces"], local=self.settings.data["workspaces"]),
                "runtime_errors": registry.runtime_errors,
                "history_roots": {k: str(v) for k, v in history.roots.items()},
                "history_metadata_paths": self.metadata_status(history),
                "native_metadata_by_agent": native.metadata_status(history, registry) if include_native else {},
                "models_by_agent": {k: registry.models(k) for k in registry.items},
                "magpie": registry.magpie[0] if registry.magpie else None,
                "mode": "local-cli", "model_gateway": False}

    def native_metadata(self, args):
        if not isinstance(args, dict) or not isinstance(args.get("agent"), str):
            raise HubError("invalid_arguments", "缺少明确的 Agent 目标")
        change = dict(args)
        target = change.pop("agent")
        with self.jobs.lock:
            adapter = self.registry.get(target)
            history = self.history
            if target in self.jobs.metadata_writes:
                raise HubError("busy", "此环境已有原生改名操作，请等待结果")
            for job in self.jobs.items.values():
                if job.agent == target and not job.finished.is_set():
                    if change.get("kind") == "session" and job.session_id == change.get("id"):
                        raise HubError(WRITER_CODE, WRITER_HINT)
                    raise HubError("busy", "请等待此环境中的任务结束后再改名")
            self.jobs.metadata_writes.add(target)
        try:
            return native.request_metadata(history, adapter, target, change)
        finally:
            with self.jobs.lock:
                self.jobs.metadata_writes.discard(target)

    def refresh(self):
        with self.jobs.lock:
            if self.jobs.metadata_writes or any(not job.finished.is_set() for job in self.jobs.items.values()):
                raise HubError("busy", "请先等待或停止当前任务，再重新检测运行环境")
        registry = Registry(self.settings)
        history = History(self.settings, registry)
        with self.jobs.lock:
            if self.jobs.metadata_writes or any(not job.finished.is_set() for job in self.jobs.items.values()):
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
            return self.status(include_native=False)
        if name == "sessions_list":
            return self.history.sessions(args.get("agent"), *page(args))
        if name == "session_read":
            return self.history.read(str(args.get("session", "")), *page(args))
        if name == "message_send":
            return self.jobs.start(args.get("agent"), args.get("message"), args.get("workspace", ""),
                                   args.get("session_id"), args.get("model"), args.get("effort"),
                                   args.get("attachments", []))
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
