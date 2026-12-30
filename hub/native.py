"""Public projections of native metadata and panel-only Codex renames."""

import os
import subprocess
from pathlib import Path

from . import codex_metadata as metadata
from .settings import HubError

# The worker must run from its own source. Use its pure projections locally
# as well so the same native fields are exposed in every environment.
from .remote_worker import (native_index_titles, native_metadata_paths, native_model_items,
                            native_models_from_home, native_reparse as _reparse, native_title,
                            native_valid_id as valid_model_id, transcript_metadata)


def _config_root(home):
    if home is None:
        value = os.environ.get("CODEX_HOME")
        path = Path(value).expanduser() if value else Path.home() / ".codex"
    else:
        path = Path(home).expanduser()
    if not path.is_absolute() or "\x00" in str(path) or len(str(path)) > 4096:
        return None
    if _reparse(path):
        return None
    try:
        path = path.resolve()
    except OSError:
        return None
    if not path.is_dir():
        return None
    return path


def read_models(agent, home=None):
    """Return {items, current, source} from public native configuration."""
    empty = {"items": [], "current": None, "source": "unsupported"}
    if agent != "codex":
        return empty
    root = _config_root(home)
    if root is None:
        return {"items": [], "current": None, "source": "default"}
    return native_models_from_home(root)


def project_remote_models(result):
    """Keep the public model fields even if a worker returns extra metadata."""
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        raise ValueError("远端 worker 返回的原生模型列表无效")
    source = result.get("source")
    return {"items": native_model_items(result["items"], "id", "name"),
            "current": valid_model_id(result.get("current")),
            "source": source if source in ("models_cache", "config", "default", "unsupported") else ""}


def metadata_paths(agent, root):
    """Return the fixed public metadata files that may supply native titles."""
    if agent != "codex" or not isinstance(root, (str, os.PathLike)):
        return []
    path = Path(root).expanduser()
    if _reparse(path):
        return []
    try:
        path = path.resolve()
    except OSError:
        return []
    if not path.is_absolute() or _reparse(path) or not path.is_dir():
        return []
    return native_metadata_paths(agent, path)


def read_session_index(path, agent="codex"):
    """Read only the public id/title projection from the fixed index file."""
    return native_index_titles(path) if agent == "codex" else {}


def _remote_result(result, workspaces, change):
    """Only forward recognized fields and locally defined diagnostics to the panel."""
    def project_item(row, kind):
        if not isinstance(row, dict):
            raise metadata.MetadataError("native_schema")
        key, path, name = row.get("id"), row.get("path"), row.get("name")
        if (not isinstance(path, str) or path not in workspaces
                or (kind == "project" and key != path)
                or (kind == "session" and (not metadata.valid_thread(key) or row.get("session_id") != key))
                or not isinstance(name, str) or (name and not metadata.valid_text(name))
                or type(row.get("can_rename")) is not bool or row.get("can_pin") is not False):
            raise metadata.MetadataError("native_schema")
        reason = ""
        if not row["can_rename"]:
            reason = row.get("rename_reason")
            if reason not in metadata.ERRORS.values():
                reason = metadata.ERRORS["native_not_found"]
        clean = metadata.item(kind, key, path, name, reason)
        for field in ("project_id", "model", "effort"):
            if metadata.valid_text(row.get(field), 200):
                clean[field] = row[field]
        section = row.get("section")
        if isinstance(section, dict) and all(metadata.valid_text(section.get(k), 100) for k in ("id", "name")):
            clean["section"] = {k: section[k] for k in ("id", "name")}
        return clean

    if not isinstance(result, dict):
        raise metadata.MetadataError("native_schema")
    if "error" in result:
        raise metadata.MetadataError("native_unverified" if change else "native_unavailable")
    if "code" in result:
        code = result["code"]
        if isinstance(code, str) and code in metadata.ERRORS:
            raise metadata.MetadataError(code)
        raise metadata.MetadataError("native_schema")
    if change is not None:
        row = project_item(result.get("item"), change["kind"])
        if (result.get("verified") is not True or row["id"] != change["id"]
                or row["name"] != change["name"] or not row["can_rename"]):
            raise metadata.MetadataError("native_unverified")
        return {"item": row, "verified": True}
    if not all(isinstance(result.get(field), list) for field in ("projects", "sessions")):
        raise metadata.MetadataError("native_schema")
    projected = {"models": native_model_items(result.get("models"), "id", "name")}
    for kind in ("project", "session"):
        reason = kind + "_reason"
        if reason in result:
            if result[reason] != metadata.ERRORS["native_schema"] or result[kind + "s"]:
                raise metadata.MetadataError("native_schema")
            projected[reason] = result[reason]
        projected[kind + "s"] = [project_item(row, kind) for row in result[kind + "s"]]
    return projected


def request_metadata(history, adapter, target, change=None):
    settings = history.settings
    try:
        if adapter.key != "codex":
            raise metadata.MetadataError("unsupported")
        runtime = adapter.runtime
        runtime_id = runtime.id if runtime else "local"
        with settings.lock:
            history.require(target)
            if change is not None:
                metadata.validate_change(change)
            allowed = (settings.data["runtime_workspaces"].get(runtime_id, []) if runtime
                       else settings.data["workspaces"])
            workspaces = [p for p in allowed if metadata.valid_text(p)] if isinstance(allowed, list) else []
        if (not workspaces and (runtime or change)) or (change and change["kind"] == "project" and change["id"] not in workspaces):
            raise metadata.MetadataError("workspace_denied")
        if not adapter.command:
            raise metadata.MetadataError("native_unavailable")
        root = history.roots[target]
        if runtime:
            spec = history.remote.get(target, {})
            if (target != runtime.id + "/codex" or spec.get("runtime") is not runtime
                    or spec.get("agent") != "codex" or not spec.get("python") or root != spec.get("root")):
                raise metadata.MetadataError("native_domain")
            payload = {"op": "native_metadata", "agent": "codex", "root": root,
                       "command": adapter.command, "workspaces": workspaces, "change": change}
            result = _remote_result(runtime.request(payload), workspaces, change)
            history.require(target)
            return result
        configured = settings.data["roots"].get("codex")
        if target != "codex" or (configured and Path(configured).expanduser() != root):
            raise metadata.MetadataError("native_domain")

        def authorize(path):
            history.require(target)
            settings.workspace(path)

        result = metadata.native_request(adapter.command, root, workspaces, change, authorize)
        history.require(target)
        return result
    except metadata.MetadataError as exc:
        raise HubError(exc.code, str(exc)) from None
    except (ValueError, TypeError, KeyError, OSError, RuntimeError, subprocess.SubprocessError):
        code = "native_unverified" if change else "native_unavailable"
        raise HubError(code, metadata.ERRORS[code]) from None


def metadata_status(history, registry):
    result = {}
    for target, adapter in registry.items.items():
        try:
            result[target] = request_metadata(history, adapter, target)
            models = native_model_items(result[target].pop("models", []), "id", "name")
            if models and adapter.supports_model():
                current = registry.models(target).get("current")
                registry._model_cache[target] = {"source": "model/list", "current": current, "items": models}
        except HubError as exc:
            result[target] = {"projects": [], "sessions": [], "code": exc.code, "reason": str(exc)}
    return result
