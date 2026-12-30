"""Read-only projections of native Agent metadata."""

import os
from pathlib import Path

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
