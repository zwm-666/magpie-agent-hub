import json
import os
import sqlite3
import sys
import re
from itertools import islice
from pathlib import Path

try:
    import tomllib
except ImportError:  # Python 3.9 and 3.10
    tomllib = None

MAX_LINE = 2 * 1024 * 1024
MAX_FILES = 10000
MAX_TEXT = 64000
AGENTS = ("codex", "claude", "hermes")
MAX_NATIVE_READ = 2 * 1024 * 1024
MAX_NATIVE_LINES = 10000
MAX_MODELS = 500
MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}$")


def native_reparse(path):
    try:
        info = Path(path).lstat()
    except OSError:
        return True
    return Path(path).is_symlink() or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def native_read_file(path):
    if native_reparse(path) or not path.is_file():
        return None
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_NATIVE_READ + 1)
    except (OSError, UnicodeError):
        return None
    return data if len(data) <= MAX_NATIVE_READ else None


def native_config_root(home):
    path = Path(home)
    if not path.is_absolute() or "\x00" in str(path) or len(str(path)) > 4096:
        fail("配置根路径无效")
    if native_reparse(path):
        fail("配置根不能是符号链接或重解析点")
    path = Path(os.path.realpath(str(path)))
    if not path.is_dir():
        fail("配置根不存在或不是目录")
    return path


def native_valid_id(value):
    return value if isinstance(value, str) and MODEL_ID.fullmatch(value) else None


def native_visible(item):
    if not isinstance(item, dict):
        return False
    if any(item.get(key) is True for key in ("hidden", "disabled", "is_hidden")):
        return False
    if any(item.get(key) is False for key in ("available", "enabled", "is_available")):
        return False
    for key in ("visibility", "status"):
        value = item.get(key)
        if isinstance(value, str) and value.strip().lower() in (
                "hide", "hidden", "none", "unavailable", "disabled", "off", "unlisted"):
            return False
    return True


def native_models(data):
    try:
        value = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeError):
        return []
    if isinstance(value, dict):
        value = value.get("models")
    return native_model_items(value, "slug", "display_name")


def native_model_items(value, id_key, name_key):
    if not isinstance(value, list):
        return []
    result, seen = [], set()
    for item in value[:MAX_MODELS * 2]:
        if not native_visible(item):
            continue
        model_id = native_valid_id(item.get(id_key))
        if not model_id or model_id in seen:
            continue
        name = item.get(name_key)
        if not isinstance(name, str) or not name.strip():
            name = model_id
        projected = {"id": model_id, "name": name[:200]}
        levels = item.get("supported_reasoning_levels" if id_key == "slug" else "efforts")
        if isinstance(levels, list):
            efforts = [v.get("effort") if isinstance(v, dict) else v for v in levels[:16]]
            allowed = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
            efforts = list(dict.fromkeys(v for v in efforts if v in allowed))
            if efforts:
                projected["efforts"] = efforts
                default = item.get("default_reasoning_level" if id_key == "slug" else "default_effort")
                if default in efforts:
                    projected["default_effort"] = default
        result.append(projected)
        seen.add(model_id)
        if len(result) >= MAX_MODELS:
            break
    return result


def native_current(data):
    try:
        text = data.decode("utf-8")
        if tomllib is not None:
            return native_valid_id(tomllib.loads(text).get("model"))
    except (ValueError, RecursionError):
        return None
    # Without a TOML parser only accept simple top-level assignments. Stop
    # before a multiline string can be mistaken for another setting.
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") or '"""' in line or "'''" in line:
            break
        match = re.fullmatch(r"""model\s*=\s*(["'])([^"']*)\1\s*(?:#.*)?""", line)
        if match:
            return native_valid_id(match.group(2))
    return None


def native_read_models(agent, root):
    if agent != "codex":
        return {"items": [], "current": None, "source": "unsupported"}
    # A fresh installation can have a model cache before its first session.
    if not isinstance(root, str) or not root.startswith("/") or "\x00" in root:
        fail("路径必须是绝对路径")
    path = Path(root)
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        fail("历史 root 不能是符号链接或普通文件")
    config_root = native_config_root(path.parent)
    return native_models_from_home(config_root)


def native_models_from_home(config_root):
    cache = native_read_file(config_root / "models_cache.json")
    config = native_read_file(config_root / "config.toml")
    return {"items": native_models(cache) if cache is not None else [],
            "current": native_current(config) if config is not None else None,
            "source": "models_cache" if cache is not None else ("config" if config is not None else "default")}


def native_metadata_paths(agent, root):
    if agent != "codex":
        return []
    path = Path(root)
    candidate = path.parent / "session_index.jsonl"
    try:
        info = candidate.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return []
    else:
        if candidate.is_symlink() or bool(getattr(info, "st_file_attributes", 0) & 0x400):
            return []
    return [str(candidate)]


def native_title(entry, agent):
    if not isinstance(entry, dict):
        return None
    if agent == "codex":
        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        kind = entry.get("type")
        if kind == "event_msg":
            kind = payload.get("type")
        if kind not in ("session_meta", "thread_name", "thread_name_updated", "session_title", "title"):
            return None
        values = (payload.get("thread_name"), payload.get("title"),
                  entry.get("thread_name"), entry.get("title"))
    elif agent == "claude":
        values = (entry.get("custom-title"), entry.get("customTitle"))
        if entry.get("type") in ("custom-title", "title", "session_meta"):
            values += (entry.get("title"),)
    else:
        values = (entry.get("title"),)
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip().replace("\n", " ")[:100]
    return None


def native_index_titles(path):
    path = Path(path)
    if native_reparse(path) or not path.is_file():
        return {}
    # The index is append-only. Bound the read at the end so new renames
    # remain visible and never parse a fragment at the start of the window.
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, os.SEEK_END)
            start = max(0, size - MAX_NATIVE_READ - 1)
            stream.seek(start)
            data = stream.read(size - start)
            if size > MAX_NATIVE_READ:
                data = data.partition(b"\n")[2]
    except OSError:
        return {}
    result = {}
    for line in data.rstrip(b"\r\n").rsplit(b"\n", MAX_NATIVE_LINES)[-MAX_NATIVE_LINES:]:
        try:
            item = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeError):
            continue
        if not isinstance(item, dict):
            continue
        sid = item.get("id") or item.get("session_id") or item.get("sessionId")
        title = item.get("thread_name", item.get("title"))
        if isinstance(sid, str) and sid and isinstance(title, str):
            if title.strip():
                result[sid] = title.strip().replace("\n", " ")[:100]
            else:
                result.pop(sid, None)
    return result


def fail(message):
    raise ValueError(message)


def page(payload):
    try:
        offset = int(payload.get("offset", 0))
        limit = int(payload.get("limit", 100))
    except (TypeError, ValueError):
        fail("分页参数无效")
    if offset < 0 or limit < 1 or limit > 200:
        fail("分页参数超出范围")
    return offset, limit


def absolute_dir(value):
    if not isinstance(value, str) or not value.startswith("/") or "\x00" in value:
        fail("路径必须是绝对路径")
    path = os.path.realpath(value)
    if not os.path.isdir(path):
        fail("路径不存在或不是目录")
    return path


def inside(path, root):
    try:
        return os.path.commonpath((os.path.realpath(path), os.path.realpath(root))) == os.path.realpath(root)
    except (OSError, ValueError):
        return False


def safe_root(value):
    root = absolute_dir(value)
    if os.path.islink(value):
        fail("历史 root 不能是符号链接")
    return root


def safe_file(path, root, suffix=None):
    if suffix and not path.name.endswith(suffix):
        return False
    try:
        return (inside(path, root) and not path.is_symlink() and path.is_file() and
                os.path.realpath(path) == str(path.resolve()))
    except OSError:
        return False


def json_records(path):
    try:
        with path.open("rb") as stream:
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
                except (ValueError, UnicodeError):
                    continue
                if isinstance(value, dict):
                    yield value
    except (OSError, UnicodeError):
        return


def text_content(value):
    if isinstance(value, str):
        stripped = value.lstrip()
        if stripped[:1] in ("{", "["):
            try:
                return text_content(json.loads(value))
            except (ValueError, TypeError):
                pass
        return value
    if isinstance(value, dict):
        value = [value]
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict) and item.get("type") in ("text", "input_text", "output_text"):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def public_message(agent, entry):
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
        role = item.get("role")
        text = text_content(item.get("content"))
    else:
        if entry.get("type") not in ("user", "assistant") or entry.get("isMeta"):
            return None
        item = entry.get("message") or {}
        if not isinstance(item, dict):
            return None
        role = entry.get("type")
        text = text_content(item.get("content"))
    if not text:
        return None
    return {"role": role, "text": text[:MAX_TEXT], "timestamp": entry.get("timestamp"),
            "truncated": len(text) > MAX_TEXT}


def files(root, suffix):
    result = []
    for directory, subdirs, names in os.walk(root, topdown=True, followlinks=False):
        subdirs[:] = [name for name in subdirs
                      if not os.path.islink(os.path.join(directory, name)) and
                      inside(os.path.join(directory, name), root)]
        for name in names:
            path = Path(directory) / name
            if safe_file(path, root, suffix):
                result.append(path)
                if len(result) >= MAX_FILES:
                    return result
    return result


def transcript_metadata(agent, records):
    """Use the latest explicit title in the bounded transcript prefix."""
    session_id, cwd, title = "", "", None
    context = {}
    for entry in islice(records, 1000):
        if agent == "codex" and entry.get("type") == "session_meta":
            payload = entry.get("payload")
            if isinstance(payload, dict):
                session_id = str(payload.get("id") or session_id)
                cwd = str(payload.get("cwd") or cwd)
        elif agent == "codex" and entry.get("type") == "turn_context":
            payload = entry.get("payload")
            if isinstance(payload, dict):
                context = {k: native_valid_id(payload.get(k)) for k in ("model", "effort")}
        elif agent == "claude":
            session_id = str(entry.get("sessionId") or session_id)
            cwd = str(entry.get("cwd") or cwd)
        title = native_title(entry, agent) or title
    if not session_id:
        return None
    return {"id": agent + ":" + session_id, "agent": agent, "session_id": session_id,
            "title": title or session_id, "title_source": "session_jsonl" if title else "session_id",
            "cwd": cwd, **context}


def session_rows(agent, root):
    rows = {}
    index_titles = native_index_titles(Path(root).parent / "session_index.jsonl") if agent == "codex" else {}
    for path in files(root, ".jsonl"):
        if agent == "claude" and (any(part.lower() == "subagents" for part in path.parts) or
                                  path.name.lower().startswith("agent-")):
            continue
        try:
            updated = path.stat().st_mtime
        except OSError:
            continue
        row = transcript_metadata(agent, json_records(path))
        if not row:
            continue
        session_id = row["session_id"]
        if session_id in index_titles:
            row["title"], row["title_source"] = index_titles[session_id], "session_index"
        row.update(updated=updated, _path=str(path))
        old = rows.get(session_id)
        if old is None or updated >= old["updated"]:
            rows[session_id] = row
    result = list(rows.values())
    result.sort(key=lambda item: item["updated"], reverse=True)
    return result


def json_sessions(agent, root, offset, limit):
    rows = session_rows(agent, root)
    output = [{key: value for key, value in row.items() if not key.startswith("_")}
              for row in rows[offset:offset + limit]]
    return {"items": output, "total": len(rows), "offset": offset, "limit": limit}


def json_read(agent, root, session_id, offset, limit):
    rows = session_rows(agent, root)
    row = next((item for item in rows if item["session_id"] == session_id), None)
    if row is None:
        fail("会话不存在")
    messages = []
    total = 0
    for entry in json_records(Path(row["_path"])):
        message = public_message(agent, entry)
        if message:
            if offset <= total < offset + limit:
                messages.append(message)
            total += 1
    return {"items": messages, "total": total,
            "offset": offset, "limit": limit}


def table_columns(db, table):
    if table not in ("sessions", "messages"):
        fail("表名不受支持")
    return {str(row[1]) for row in db.execute("PRAGMA table_info(" + table + ")")}


def hermes_db(root):
    path = Path(root) / "state.db"
    if not safe_file(path, root):
        fail("Hermes state.db 不存在、越界或是符号链接")
    try:
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        db.execute("PRAGMA query_only=ON")
        return db
    except sqlite3.Error as exc:
        fail("Hermes state.db 不可读取")


_HERMES_INTERNAL_SOURCES = ("tool", "subagent", "kanban", "oneshot", "cron")


def hermes_session_filter(columns):
    clauses = []
    if "hidden" in columns:
        clauses.append("COALESCE(hidden, 0) = 0")
    if "archived" in columns:
        clauses.append("COALESCE(archived, 0) = 0")
    if "source" in columns:
        clauses.append("(source IS NULL OR source NOT IN (" + ",".join("?" for _ in _HERMES_INTERNAL_SOURCES) + "))")
    if "model_config" in columns:
        clauses.append("CASE WHEN json_valid(model_config) THEN "
                       "json_extract(model_config, '$._delegate_from') ELSE NULL END IS NULL")
    params = list(_HERMES_INTERNAL_SOURCES) if "source" in columns else []
    return (" AND ".join(clauses) or "1 = 1", params)


def hermes_public_session(db, columns, session_id):
    where, params = hermes_session_filter(columns)
    row = db.execute("SELECT id FROM sessions WHERE id = ? AND " + where,
                     [session_id] + params).fetchone()
    return row is not None


def hermes_sessions(root, offset, limit):
    db = hermes_db(root)
    try:
        columns = table_columns(db, "sessions")
        required = {"id"}
        if not required.issubset(columns):
            fail("Hermes sessions schema 不受支持")
        selected = [name for name in ("id", "title", "cwd", "started_at", "last_activity_at", "hidden")
                    if name in columns]
        query = "SELECT " + ",".join(selected) + " FROM sessions"
        where, params = hermes_session_filter(columns)
        query += " WHERE " + where
        order = "last_activity_at" if "last_activity_at" in columns else "started_at" if "started_at" in columns else "id"
        query += " ORDER BY " + order + " DESC"
        raw = db.execute(query, params).fetchall()
        rows = []
        for values in raw:
            item = dict(zip(selected, values))
            sid = str(item.get("id") or "")
            if not sid:
                continue
            updated = item.get("last_activity_at") or item.get("started_at") or ""
            title = native_title(item, "hermes")
            rows.append({"id": "hermes:" + sid, "agent": "hermes", "session_id": sid,
                         "title": title or sid, "title_source": "hermes" if title else "session_id",
                         "cwd": str(item.get("cwd") or ""), "updated": updated})
        return {"items": rows[offset:offset + limit], "total": len(rows),
                "offset": offset, "limit": limit}
    finally:
        db.close()


def hermes_read(root, session_id, offset, limit):
    db = hermes_db(root)
    try:
        columns = table_columns(db, "messages")
        required = {"session_id", "role", "content"}
        if not required.issubset(columns):
            fail("Hermes messages schema 不受支持")
        session_columns = table_columns(db, "sessions")
        if not hermes_public_session(db, session_columns, session_id):
            fail("会话不存在")
        selected = [name for name in ("id", "session_id", "role", "content", "timestamp", "active",
                                      "compacted", "display_order", "display_identity")
                    if name in columns]
        query = "SELECT " + ",".join(selected) + " FROM messages WHERE session_id = ? AND role IN ('user', 'assistant')"
        if "active" in columns and "compacted" in columns:
            query += " AND (active = 1 OR compacted = 1)"
        elif "active" in columns:
            query += " AND active = 1"
        elif "compacted" in columns:
            query += " AND compacted = 1"
        if "display_kind" in columns:
            query += " AND (display_kind IS NULL OR display_kind NOT IN ('hidden', 'steer'))"
        if "_compressed_summary" in columns:
            query += " AND COALESCE(_compressed_summary, 0) = 0"
        if "display_metadata" in columns:
            query += " AND (display_metadata IS NULL OR json_valid(display_metadata) = 0 OR " \
                     "COALESCE(json_extract(display_metadata, '$.model_only'), 0) != 1)"
        if "display_order" in columns:
            query += " ORDER BY display_order" + (", id" if "id" in columns else "")
        elif "timestamp" in columns:
            query += " ORDER BY timestamp" + (", id" if "id" in columns else "")
        elif "id" in columns:
            query += " ORDER BY id"
        rows = []
        for values in db.execute(query, (session_id,)).fetchall():
            item = dict(zip(selected, values))
            text = text_content(item.get("content"))
            if not text and isinstance(item.get("content"), str):
                try:
                    text = text_content(json.loads(item["content"]))
                except (ValueError, TypeError):
                    pass
            if not text:
                continue
            rows.append({"role": item["role"], "text": text[:MAX_TEXT],
                         "timestamp": item.get("timestamp"), "truncated": len(text) > MAX_TEXT,
                         "_id": item.get("id"), "_identity": item.get("display_identity"),
                         "_active": bool(item.get("active", 0)),
                         "_order": item.get("display_order") or item.get("id", 0)})
        if "display_identity" in columns:
            deduped = {}
            without_identity = []
            for item in rows:
                identity = item.pop("_identity", None)
                if identity is None or identity == "":
                    without_identity.append(item)
                    continue
                previous = deduped.get(identity)
                rank = (int(item.pop("_active", False)), item.get("_order") or 0, item.get("_id") or 0)
                if previous is None or rank > previous[0]:
                    if previous is not None:
                        previous[1].update({})
                    deduped[identity] = (rank, item)
            rows = without_identity + [value[1] for value in deduped.values()]
        rows.sort(key=lambda item: (item.get("_order") is None, item.get("_order") or 0,
                                    item.get("timestamp") or ""))
        for item in rows:
            item.pop("_id", None)
            item.pop("_active", None)
            item.pop("_order", None)
        return {"items": rows[offset:offset + limit], "total": len(rows),
                "offset": offset, "limit": limit, "projection": "public-single-session",
                "lineage_complete": False}
    finally:
        db.close()


def handle(payload):
    if not isinstance(payload, dict):
        fail("请求必须是 JSON 对象")
    operation = payload.get("op")
    if operation == "workspace":
        return {"path": absolute_dir(payload.get("path"))}
    if operation not in ("sessions", "read", "models", "metadata_paths"):
        fail("操作不受支持")
    agent = payload.get("agent")
    if agent not in AGENTS:
        fail("Agent 不受支持")
    if operation == "models":
        return native_read_models(agent, payload.get("root"))
    root = safe_root(payload.get("root"))
    if operation == "metadata_paths":
        return {"paths": native_metadata_paths(agent, root)}
    offset, limit = page(payload)
    if agent == "hermes":
        if operation == "sessions":
            return hermes_sessions(root, offset, limit)
        return hermes_read(root, str(payload.get("session_id") or ""), offset, limit)
    if operation == "sessions":
        return json_sessions(agent, root, offset, limit)
    return json_read(agent, root, str(payload.get("session_id") or ""), offset, limit)


def main():
    try:
        value = json.loads(sys.stdin.buffer.read(2 * 1024 * 1024 + 1))
        if not isinstance(value, dict):
            fail("请求必须是 JSON 对象")
        result = handle(value)
        sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    except (ValueError, TypeError, sqlite3.Error, OSError) as exc:
        sys.stdout.write(json.dumps({"error": str(exc)[:500]}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
