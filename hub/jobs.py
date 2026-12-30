import base64
import tempfile
import json
import os
import re
import signal
import secrets
import subprocess
import threading
import time
import uuid
from collections import deque
from pathlib import Path

from .agents import public_events
from .attachments import prepare
from .codex_metadata import WRITER_CODE, WRITER_HINT, writer_conflict
from .settings import HubError


def safe_error(text):
    text = re.sub(r"(?i)(?:sk-|sess-)[A-Za-z0-9_-]{10,}", "[已隐藏凭据]", str(text))
    text = re.sub(r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?)[^\s\"']+", r"\1[已隐藏]", text)
    return text[:2000]


class Job:
    def __init__(self, agent, argv, prompt, cwd, session_id=None, timeout=1800, parser_agent=None, cancel_hook=None, cleanup_hook=None):
        self.id = str(uuid.uuid4())
        self.agent = agent
        self.parser_agent = parser_agent or agent
        self.session_id = session_id
        self.argv, self.prompt, self.cwd = argv, prompt, cwd
        self.images = []
        self.timeout = timeout
        self.events = deque(maxlen=2000)
        self.sequence = 0
        self.buffered_chars = 0
        self.status = "queued"
        self.process = None
        self.windows_job = None
        self.lock = threading.RLock()
        self.cancel_lock = threading.RLock()
        self.cancelled = threading.Event()
        self.finished = threading.Event()
        self.stderr = ""
        self.stderr_conflict = False
        self.error_code = None
        self.exit_code = None
        self.on_finished = self.finished.set
        self.cancel_hook = cancel_hook
        self.cleanup_hook = cleanup_hook
        self.remote_cancelled = False
        self.cancel_problem = None

    def emit(self, event):
        with self.lock:
            if event.get("code") == WRITER_CODE:
                if self.error_code == WRITER_CODE:
                    return
                self.error_code = WRITER_CODE
            self.sequence += 1
            event = dict(event, seq=self.sequence)
            if isinstance(event.get("text"), str) and len(event["text"]) > 64000:
                event["text"] = event["text"][:64000] + "\n[单条消息过长，已截断]"
                event["truncated"] = True
            if event.get("type") == "error":
                event["text"] = safe_error(event.get("text", ""))
            if len(self.events) >= self.events.maxlen:
                self.buffered_chars -= len(json.dumps(self.events.popleft()))
            self.events.append(event)
            self.buffered_chars += len(json.dumps(event))
            while self.buffered_chars > 2000000 and len(self.events) > 1:
                self.buffered_chars -= len(json.dumps(self.events.popleft()))

    def poll(self, after=0):
        with self.lock:
            return {"id": self.id, "agent": self.agent, "session_id": self.session_id,
                    "status": self.status, "exit_code": self.exit_code,
                    "error_code": self.error_code,
                    "events": [x for x in self.events if x["seq"] > after],
                    "cursor": self.sequence,
                    "truncated_before": self.events[0]["seq"] if self.events else 0}

    def cancel(self):
        with self.cancel_lock:
            return self._cancel()

    def _cancel(self):
        with self.lock:
            if self.finished.is_set() or self.status in ("completed", "failed", "cancelled", "cancel_unconfirmed"):
                return {"id": self.id, "accepted": False, "already_finished": True, "status": self.status}
            if self.process and self.process.poll() is not None:
                return {"id": self.id, "accepted": False, "already_finished": True, "status": "finishing"}
            self.cancelled.set()
            active = self.process is not None and self.process.poll() is None
            hook = self.cancel_hook if not self.remote_cancelled and active else None
            if hook:
                self.remote_cancelled = True
        if hook:
            try:
                hook()
            except (HubError, OSError, subprocess.SubprocessError) as exc:
                with self.lock:
                    self.cancel_problem = str(exc)
                self.emit({"type": "error", "text": str(exc)})
        self.terminate()
        return {"id": self.id, "accepted": True, "already_finished": False,
                "confirmed": False if self.cancel_problem else bool(hook),
                "status": "cancel_unconfirmed" if self.cancel_problem else "cancelling"}

    def terminate(self):
        with self.lock:
            process = self.process
        if process is None or process.poll() is not None:
            return
        if os.name == "nt":
            # Target only this job's process tree, never a process name or a user-supplied PID.
            from . import windows_process
            if self.windows_job:
                windows_process.terminate(self.windows_job)
            else:
                process.kill()
        else:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _stderr(self):
        while True:
            data = self.process.stderr.read(4096)
            if not data:
                break
            with self.lock:
                self.stderr = (self.stderr + data.decode("utf-8", errors="replace"))[-16000:]
                if self.parser_agent == "codex" and writer_conflict(self.stderr):
                    self.stderr_conflict = True

    def _watch(self):
        start = time.monotonic()
        while not self.finished.wait(0.2):
            if self.cancelled.is_set():
                self.cancel()
                return
            if time.monotonic() - start > self.timeout:
                self.emit({"type": "error", "text": "Agent 超时，已取消本次进程"})
                self.cancel()
                return

    def run(self):
        error_seen = False
        stderr_thread = None
        image_dir = None
        try:
            with self.lock:
                if self.cancelled.is_set():
                    return
                if self.images:
                    image_dir = tempfile.TemporaryDirectory(prefix="magpie-images-")
                    for index, (suffix, content) in enumerate(self.images):
                        path = Path(image_dir.name) / (str(index) + suffix)
                        path.write_bytes(base64.b64decode(content))
                        self.argv.append("--image=" + str(path))
                    self.images = []
                self.status = "running"
                self.process = subprocess.Popen(self.argv, shell=False, cwd=self.cwd,
                                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                stderr=subprocess.PIPE,
                                                start_new_session=(os.name != "nt"),
                                                creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) | 4) if os.name == "nt" else 0)
                if os.name == "nt":
                    from . import windows_process
                    self.windows_job = windows_process.attach_and_resume(self.process)
            stderr_thread = threading.Thread(target=self._stderr, daemon=True)
            stderr_thread.start()
            threading.Thread(target=self._watch, daemon=True).start()
            # Text is stdin data, never shell syntax or an agent option.
            self.process.stdin.write(self.prompt.encode("utf-8"))
            self.process.stdin.close()
            self.prompt = ""
            while True:
                line = self.process.stdout.readline(2 * 1024 * 1024 + 1)
                if not line:
                    break
                if len(line) > 2 * 1024 * 1024:
                    raise HubError("event_too_large", "Agent 输出单条事件过大，已停止以保护本机内存")
                try:
                    value = json.loads(line)
                except (ValueError, UnicodeError):
                    # Do not print arbitrary output: it may contain credentials or hidden content.
                    continue
                for event in public_events(self.parser_agent, value):
                    if event["type"] == "session":
                        if self.session_id and event["session_id"] != self.session_id:
                            continue
                        self.session_id = event["session_id"]
                    if event["type"] == "error":
                        error_seen = True
                    self.emit(event)
            self.exit_code = self.process.wait(timeout=10)
            stderr_thread.join(timeout=3)
            if self.stderr_conflict and not self.cancelled.is_set():
                error_seen = True
                self.emit({"type": "error", "code": WRITER_CODE, "text": WRITER_HINT})
            elif self.exit_code and not self.cancelled.is_set() and self.error_code != WRITER_CODE:
                error_seen = True
                # Codex stderr can mix unrelated plugin diagnostics into the failure.
                detail = self.stderr if self.parser_agent != "codex" else ""
                self.emit({"type": "error", "text": detail or "Agent 非零退出；请在原生终端检查登录和审批状态"})
        except (OSError, subprocess.SubprocessError, HubError) as exc:
            error_seen = True
            self.emit({"type": "error", "text": str(exc)})
            if self.cancel_hook and self.process and self.process.poll() is None:
                try:
                    self.cancel_hook()
                except (HubError, OSError, subprocess.SubprocessError) as stop_error:
                    self.emit({"type": "error", "text": str(stop_error)})
            try:
                self.terminate()
            except (OSError, subprocess.SubprocessError):
                pass
        finally:
            self.prompt = ""
            if self.process:
                if self.windows_job:
                    from . import windows_process
                    windows_process.close(self.windows_job)
                    self.windows_job = None
                for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
                    if stream:
                        try:
                            stream.close()
                        except OSError:
                            pass
                try:
                    self.process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
            self.images = []
            if image_dir:
                try:
                    image_dir.cleanup()
                except OSError:
                    error_seen = True
                    self.emit({"type": "error", "text": "清理临时图片失败，请检查本机临时目录"})
            with self.cancel_lock:
                if self.cleanup_hook and not self.cancel_problem:
                    try:
                        self.cleanup_hook()
                    except (HubError, OSError, subprocess.SubprocessError) as cleanup_error:
                        self.cancel_problem = str(cleanup_error)
                        self.emit({"type": "error", "text": str(cleanup_error)})
                with self.lock:
                    self.status = "cancel_unconfirmed" if self.cancel_problem else ("cancelled" if self.cancelled.is_set() else ("failed" if error_seen else "completed"))
                    self.stderr = ""
                self.emit({"type": "done", "status": self.status})
                self.on_finished()


class Jobs:
    def __init__(self, registry, settings, history):
        self.registry, self.settings, self.history = registry, settings, history
        self.items = {}
        self.busy = set()
        self.metadata_writes = set()
        self.owned_sessions = set()
        self.lock = threading.RLock()

    def start(self, agent, prompt, workspace, session_id=None, model=None, effort=None, attachments=None):
        prompt, images = prepare(prompt, [] if attachments is None else attachments)
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 100000 or "\x00" in prompt:
            raise HubError("invalid_prompt", "消息不能为空、包含空字符或超过 100000 字符")
        with self.lock:
            registry, history = self.registry, self.history
        adapter = registry.get(agent)
        if model is not None:
            if not isinstance(model, str):
                raise HubError("invalid_model", "模型选择必须是原生模型标识")
            if model and model not in {item["id"] for item in registry.models(agent)["items"]}:
                raise HubError("invalid_model", "该模型不在此目标的原生模型列表中，请重新检测后选择")
        if effort is not None:
            if not model or not isinstance(effort, str) or not any(
                    row['id'] == model and effort in row.get('efforts', []) for row in registry.models(agent)['items']):
                raise HubError('invalid_effort', '请为所选模型选择支持的推理强度')
        runtime_id = adapter.runtime.id if adapter.runtime else "local"
        cwd = self.settings.workspace(workspace, runtime_id)
        if adapter.runtime:
            try:
                cwd = adapter.runtime.request({"op": "workspace", "path": cwd})["path"]
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
                raise HubError("runtime_error", str(exc)[:500])
        if session_id and (agent, session_id) not in self.owned_sessions:
            # Resuming reads an existing conversation, so a history grant is also required.
            history.require(agent)
        token = secrets.token_hex(16)
        argv = adapter.argv(session_id, cwd=cwd, job_token=token, model=model, effort=effort, images=bool(images))
        if adapter.runtime and images:
            prompt = json.dumps([prompt, images], ensure_ascii=False)
        key = (agent, session_id) if session_id else None
        with self.lock:
            if registry is not self.registry:
                raise HubError("busy", "准备发送时运行环境已重新检测，请确认目标后重试")
            if agent in self.metadata_writes:
                raise HubError("busy", "正在更新原生名称，请稍后再发送")
            active = [j for j in self.items.values() if not j.finished.is_set()]
            if len(active) >= 4:
                raise HubError("busy", "最多同时运行 4 个本地 Agent 进程")
            if key in self.busy:
                raise HubError("session_busy", "此会话已有面板任务运行，请等待或取消")
            if len(self.items) >= 100:
                for old in list(self.items):
                    if self.items[old].finished.is_set():
                        del self.items[old]
                        break
            cancel_hook = None
            cleanup_hook = None
            if adapter.runtime:
                from .remote_execution import cancel_remote, cleanup_remote
                cancel_hook = lambda: cancel_remote(adapter.runtime, adapter.remote_python, token)
                cleanup_hook = lambda: cleanup_remote(adapter.runtime, adapter.remote_python, token)
            job = Job(agent, argv, prompt, os.getcwd() if adapter.runtime else cwd,
                      session_id, parser_agent=adapter.key, cancel_hook=cancel_hook, cleanup_hook=cleanup_hook)
            if not adapter.runtime:
                job.images = images
            self.items[job.id] = job
            if key:
                self.busy.add(key)
            job.on_finished = lambda: self._release(key, job)
            threading.Thread(target=job.run, daemon=True).start()
            return {"job_id": job.id}

    def _release(self, key, job):
        with self.lock:
            if job.session_id and not key and job.error_code != WRITER_CODE:
                self.owned_sessions.add((job.agent, job.session_id))
            job.finished.set()
            self.busy.discard(key)

    def get(self, job_id):
        with self.lock:
            if job_id not in self.items:
                raise HubError("not_found", "任务不存在或已从内存清理")
            return self.items[job_id]

    def close(self):
        with self.lock:
            jobs = list(self.items.values())
        for job in jobs:
            if not job.finished.is_set():
                job.cancel()
        for job in jobs:
            job.finished.wait(10)
