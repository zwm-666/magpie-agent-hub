"""Read-only Codex Desktop sidebar projection. Never grant execution in a project."""
import json
from pathlib import Path

from .codex_metadata import check_home, MetadataError, safe_path, valid_text, valid_thread


def mapping(value):
    return value if isinstance(value, dict) else {}


def ids(value):
    return list(dict.fromkeys(i for i in value if valid_text(i, 200))) if isinstance(value, list) else []


def desktop(root):
    try:
        path = check_home(Path(root)) / '.codex-global-state.json'
        if not safe_path(path, file=True):
            return {}
        with path.open('rb') as stream:
            data = stream.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            return {}
        return project_sidebar(mapping(json.loads(data)))
    except (MetadataError, OSError, ValueError, RecursionError):
        return {}


def project_sidebar(state):
    local = mapping(state.get('local-projects'))
    pins = ids(state.get('pinned-project-ids'))
    order = ids(state.get('project-order'))
    manual = mapping(state.get('sidebar-project-thread-orders'))
    projects = []
    assigned = {}
    for key in dict.fromkeys(pins + order + list(local)):
        row = mapping(local.get(key))
        roots = [p for p in ids(row.get('rootPaths')) if Path(p).is_absolute()]
        if not roots or row.get('id') != key:
            continue
        assigned[key] = roots[0]
        projects.append({'path': roots[0], 'roots': roots, 'pinned': key in pins,
                         'name': row['name'] if valid_text(row.get('name'), 200) else '',
                         'thread_order': [t for t in ids(mapping(manual.get(key)).get('threadIds')) if valid_thread(t)]})
    membership = {}
    for sid, entry in mapping(state.get('thread-project-assignments')).items():
        key = mapping(entry).get('projectId')
        if valid_thread(sid) and isinstance(key, str) and key in assigned and entry.get('projectKind') == 'local':
            membership[sid] = assigned[key]
    for sid in ids(state.get('projectless-thread-ids')):
        if valid_thread(sid):
            membership[sid] = None
    return {'projects': projects, 'membership': membership,
            'pinned': [t for t in ids(state.get('pinned-thread-ids')) if valid_thread(t)]}
