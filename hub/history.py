import json
import os
import sqlite3
import subprocess
import functools
import threading
from pathlib import Path

from .agents import text_content
from .settings import HubError, inside
from . import native


MAX_LINE = 2 * 1024 * 1024
MAX_FILES = 10000


def serialized(method):
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return run


def reparse(path):
    info = Path(path).lstat()
    return Path(path).is_symlink() or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def json_records(path):
    with Path(path).open("rb") as stream:
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line:
                return
            if len(line) > MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = stream.readline(MAX_LINE + 1)
                continue
            try:
                value = json.loads(line)
                if isinstance(value, dict):
                    yield value
            except (ValueError, UnicodeError):
                continue


class History:
    def __init__(self, settings, registry=None):
        self.settings = settings
        home = Path.home()
        self.roots = {
            "codex": Path(os.environ.get("CODEX_HOME", str(home / ".codex"))) / "sessions",
            "claude": Path(os.environ.get("CLAUDE_CONFIG_DIR", str(home / ".claude"))) / "projects",
            "hermes": Path(os.environ.get("HERMES_HOME", str(home / ".hermes"))),
        }
        for key, value in settings.data["roots"].items():
            if key in self.roots:
                self.roots[key] = Path(value).expanduser().resolve()
        self.remote = registry.remote_targets if registry else {}
        for key, spec in self.remote.items():
            self.roots[key] = spec["root"]
        self.index = {}
        self.metadata = {}
        self.lock = threading.RLock()

    def require(self, agent):
        if agent not in self.roots:
            raise HubError("unsupported_history", "该 Agent 暂未适配本地历史格式")
        if not self.settings.granted(agent):
            raise HubError("history_denied", "尚未授权读取此 Agent 的本地历史，请先在面板确认授权")

    def metadata_paths(self, agent):
        """List fixed public title metadata paths without reading their contents."""
        if agent not in self.roots:
            raise HubError("unsupported_history", "该 Agent 暂未适配本地历史格式")
        if agent in self.remote:
            spec = self.remote[agent]
            if spec["agent"] != "codex":
                return []
            result = self.remote_request(spec, {"op": "metadata_paths"})
            paths = result.get("paths", []) if isinstance(result, dict) else []
            return paths if isinstance(paths, list) else []
        return native.metadata_paths(agent, self.roots[agent])

    def files(self, agent):
        root = self.roots[agent]
        if not root.is_dir():
            return []
        found = []
        for directory, subdirs, names in os.walk(str(root), followlinks=False):
            subdirs[:] = [n for n in subdirs if not reparse(Path(directory) / n)
                          and inside(Path(directory) / n, root)
                          and not (agent == "claude" and n == "subagents")]
            for name in names:
                p = Path(directory) / name
                if agent == "claude" and name.startswith("agent-"):
                    continue
                if name.endswith(".jsonl") and not reparse(p) and inside(p, root):
                    found.append(p)
                    if len(found) >= MAX_FILES:
                        return found
        return found

    @serialized
    def sessions(self, agent, offset=0, limit=100):
        self.require(agent)
        if agent in self.remote:
            spec = self.remote[agent]
            result = self.remote_request(spec, {"op": "sessions", "offset": offset, "limit": limit})
            for row in result["items"]:
                row["id"] = agent + ":" + row["session_id"]
                row["agent"] = agent
            return result
        if agent == "hermes":
            return self.hermes_sessions(offset, limit)
        rows = []
        index_titles = {}
        if agent == "codex":
            paths = self.metadata_paths(agent)
            if paths:
                index_titles = native.read_session_index(paths[0], agent)
        for key in list(self.index):
            if key.startswith(agent + ":"):
                del self.index[key]
        for path in self.files(agent):
            try:
                info = path.stat()
                stamp = (info.st_mtime_ns, info.st_size)
                cached = self.metadata.get((agent, path))
                if cached and cached[0] == stamp:
                    row = dict(cached[1])
                else:
                    row = native.transcript_metadata(agent, json_records(path))
                    if not row:
                        continue
                    row["updated"] = info.st_mtime
                    self.metadata[(agent, path)] = (stamp, dict(row))
                row["_path"] = path
                rows.append(row)
            except OSError:
                continue
        rows.sort(key=lambda x: x["updated"], reverse=True)
        # Native histories may contain a session split across files. Prefer newest.
        rows = list({row["id"]: row for row in reversed(rows)}.values())
        rows.sort(key=lambda x: x["updated"], reverse=True)
        for row in rows:
            self.index[row["id"]] = row.pop("_path")
            # Apply the separately mutable index only to this response.
            if row["session_id"] in index_titles:
                row["title"] = index_titles[row["session_id"]]
                row["title_source"] = "session_index"
        return {"items": rows[offset:offset + limit], "total": len(rows), "offset": offset,
                "limit": limit, "scan_limit": MAX_FILES}

    @staticmethod
    def message(agent, entry):
        if agent == "codex":
            if entry.get("type") != "response_item":
                return None
            item = entry.get("payload") or {}
            if not isinstance(item, dict):
                return None
            if item.get("type") != "message" or item.get("role") not in ("user", "assistant"):
                return None
            if item.get("phase") in ("analysis", "summary") or item.get("channel") in ("analysis", "summary"):
                return None
            role, text = item["role"], text_content(item.get("content"))
        else:
            if entry.get("type") not in ("user", "assistant") or entry.get("isMeta"):
                return None
            item = entry.get("message") or {}
            if not isinstance(item, dict):
                return None
            role, text = entry["type"], text_content(item.get("content"))
        return {"role": role, "text": text, "timestamp": entry.get("timestamp")} if text else None

    @serialized
    def read(self, key, offset=0, limit=100):
        agent, sep, sid = key.rpartition(":")
        if not sep or not sid:
            raise HubError("invalid_session", "会话标识格式错误")
        self.require(agent)
        if agent in self.remote:
            return self.remote_request(self.remote[agent], {"op": "read", "session_id": sid,
                                                          "offset": offset, "limit": limit})
        if agent == "hermes":
            return self.hermes_read(sid, offset, limit)
        # Re-index every read to re-check deleted/moved files and revoked grants.
        self.sessions(agent, 0, MAX_FILES)
        path = self.index.get(key)
        if not path or not path.is_file() or reparse(path) or not inside(path, self.roots[agent]):
            raise HubError("not_found", "会话文件不存在、路径越界或格式尚未支持")
        output, total = [], 0
        try:
            for entry in json_records(path):
                message = self.message(agent, entry)
                if message:
                    if offset <= total < offset + limit:
                        message["truncated"] = len(message["text"]) > 64000
                        message["text"] = message["text"][:64000]
                        output.append(message)
                    total += 1
        except OSError:
            raise HubError("history_unavailable", "会话正在变化或暂时无法读取，请重试")
        return {"items": output, "total": total, "offset": offset, "limit": limit}

    def hermes_sessions(self, offset, limit):
        with self.hermes_db() as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
            if not {"id", "started_at"} <= columns:
                raise HubError("unsupported_history", "当前 Hermes sessions 表结构尚未支持")
            title = "title" if "title" in columns else "NULL"
            cwd = "cwd" if "cwd" in columns else "''"
            updated = "COALESCE(last_activity_at, started_at)" if "last_activity_at" in columns else "started_at"
            where = "WHERE " + self.hermes_visible(columns)
            total = db.execute("SELECT count(*) FROM sessions " + where).fetchone()[0]
            sql = "SELECT id," + title + "," + cwd + "," + updated + " FROM sessions " + where
            rows = db.execute(sql + " ORDER BY 4 DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
            items = []
            for sid, raw_title, directory, timestamp in rows:
                name = native.native_title({"title": raw_title}, "hermes")
                items.append({"id": "hermes:" + sid, "agent": "hermes", "session_id": sid,
                              "title": name or sid, "title_source": "hermes" if name else "session_id",
                              "cwd": directory or "", "updated": timestamp or 0})
            return {"items": items, "total": total, "offset": offset, "limit": limit}

    def remote_request(self, spec, payload):
        if not spec.get("python"):
            raise HubError("remote_python_missing", "此运行环境缺少 Python 3，无法安全读取历史或校验工作目录")
        try:
            return spec["runtime"].request(dict(payload, agent=spec["agent"], root=spec["root"]))
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            raise HubError("runtime_error", str(exc)[:500])

    def hermes_read(self, sid, offset, limit):
        with self.hermes_db() as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(messages)")}
            if not {"id", "session_id", "role", "content", "timestamp"} <= columns:
                raise HubError("unsupported_history", "当前 Hermes messages 表结构尚未支持")
            session_columns = {r[1] for r in db.execute("PRAGMA table_info(sessions)")}
            if not db.execute("SELECT 1 FROM sessions WHERE id=? AND " + self.hermes_visible(session_columns), (sid,)).fetchone():
                raise HubError("not_found", "Hermes 公开会话不存在")
            where = "session_id=? AND role IN ('user','assistant')"
            if "active" in columns:
                where += " AND (active=1 OR compacted=1)" if "compacted" in columns else " AND active=1"
            if "display_kind" in columns:
                where += " AND COALESCE(display_kind,'') NOT IN ('hidden','steer')"
            if "_compressed_summary" in columns:
                where += " AND COALESCE(_compressed_summary,0)=0"
            if "display_metadata" in columns:
                where += " AND CASE WHEN json_valid(display_metadata) THEN COALESCE(json_extract(display_metadata,'$.model_only'),0) ELSE 0 END=0"
            order = "COALESCE(display_order,id)" if "display_order" in columns else "id"
            representative = "1"
            if "display_identity" in columns:
                preference = "active DESC,id DESC" if "active" in columns else "id DESC"
                representative = "ROW_NUMBER() OVER (PARTITION BY COALESCE(display_identity,id) ORDER BY " + preference + ")"
            projected = ("WITH visible AS (SELECT role,content,timestamp,id," + order +
                         " AS position," + representative + " AS representative FROM messages WHERE " +
                         where + ") ")
            total = db.execute(projected + "SELECT count(*) FROM visible WHERE representative=1", (sid,)).fetchone()[0]
            rows = db.execute(projected + "SELECT role,content,timestamp FROM visible WHERE representative=1 "
                              "ORDER BY position,id LIMIT ? OFFSET ?", (sid, limit, offset)).fetchall()
            items = []
            for role, content, timestamp in rows:
                text = content or ""
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, list):
                        text = text_content(parsed)
                except (ValueError, TypeError):
                    pass
                items.append({"role": role, "text": text[:64000], "timestamp": timestamp,
                              "truncated": len(text) > 64000})
            return {"items": items, "total": total, "offset": offset, "limit": limit,
                    "projection": "public-single-session", "lineage_complete": False}

    @staticmethod
    def hermes_visible(columns):
        predicates = ["1=1"]
        for key in ("hidden", "archived"):
            if key in columns:
                predicates.append("COALESCE(" + key + ",0)=0")
        if "source" in columns:
            predicates.append("COALESCE(source,'') NOT IN ('tool','subagent','kanban','oneshot','cron')")
        if "model_config" in columns:
            predicates.append("CASE WHEN json_valid(model_config) THEN json_extract(model_config,'$._delegate_from') ELSE NULL END IS NULL")
        return " AND ".join(predicates)

    def hermes_db(self):
        from contextlib import contextmanager

        @contextmanager
        def connection():
            root = self.roots["hermes"]
            path = root / "state.db"
            if not path.is_file() or reparse(path) or not inside(path, root):
                raise HubError("not_found", "Hermes state.db 不存在或路径不在授权根目录")
            db = None
            try:
                db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
                db.execute("PRAGMA query_only=ON")
                yield db
            except sqlite3.Error:
                raise HubError("history_unavailable", "Hermes 数据库暂时不可读或格式不受支持")
            finally:
                if db:
                    db.close()
        return connection()
