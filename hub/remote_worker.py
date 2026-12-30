import json
import os
import sqlite3
import sys
from pathlib import Path

MAX_LINE = 2 * 1024 * 1024
MAX_FILES = 10000
MAX_TEXT = 64000
AGENTS = ("codex", "claude", "hermes")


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


def session_rows(agent, root):
    rows = {}
    for path in files(root, ".jsonl"):
        if agent == "claude" and (any(part.lower() == "subagents" for part in path.parts) or
                                  path.name.lower().startswith("agent-")):
            continue
        session_id = ""
        cwd = ""
        title = ""
        try:
            updated = path.stat().st_mtime
        except OSError:
            continue
        for number, entry in enumerate(json_records(path)):
            if agent == "codex" and entry.get("type") == "session_meta":
                payload = entry.get("payload") or {}
                if not isinstance(payload, dict):
                    continue
                session_id = str(payload.get("id") or session_id)
                cwd = str(payload.get("cwd") or cwd)
            elif agent == "claude":
                session_id = str(entry.get("sessionId") or session_id)
                cwd = str(entry.get("cwd") or cwd)
            message = public_message(agent, entry)
            if message and message["role"] == "user" and not title:
                title = message["text"].replace("\n", " ")[:100]
            if (session_id and title) or number >= 79:
                break
        if session_id:
            row = {"id": agent + ":" + session_id, "agent": agent, "session_id": session_id,
                   "title": title or session_id, "cwd": cwd, "updated": updated, "_path": str(path)}
            old = rows.get(session_id)
            if old is None or row["updated"] >= old["updated"]:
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
            rows.append({"id": "hermes:" + sid, "agent": "hermes", "session_id": sid,
                         "title": str(item.get("title") or sid)[:100], "cwd": str(item.get("cwd") or ""),
                         "updated": updated})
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
    if operation not in ("sessions", "read"):
        fail("操作不受支持")
    agent = payload.get("agent")
    if agent not in AGENTS:
        fail("Agent 不受支持")
    root = safe_root(payload.get("root"))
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
