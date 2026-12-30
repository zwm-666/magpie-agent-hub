"""Offline, fixture-only Codex metadata protocol double."""
import json
import os
from pathlib import Path
import sys


home = Path.cwd()
state = home / "fixture.json"
assert Path(os.environ["CODEX_HOME"]) == home and state.is_file()
data = json.loads(state.read_text(encoding="utf-8"))
mode = data.get("mode")
if sys.argv[1:] == ["--version"]:
    print("codex-cli 0.180.0" if mode != "version" else "fixture unknown")
    sys.exit()
assert sys.argv[1:] == ["app-server", "--listen", "stdio://"]
project, thread = data["project"], data["thread"]
project_id = {"projectId": project["id"]}


def respond(request, result=None, error=None):
    body = {"error": error} if error else {"result": result}
    print(json.dumps(dict(body, id=request["id"])), flush=True)


for line in sys.stdin.buffer:
    request = json.loads(line)
    method, params = request["method"], request.get("params", {})
    with (home / "calls").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(request) + "\n")
    if method == "initialize":
        assert params["capabilities"]["experimentalApi"] is True
        result = {"codexHome": str(home.parent if mode == "other_home" else home)}
    elif method == "initialized":
        print(json.dumps({"method": "fixture/ready"}), flush=True)
        continue
    elif method == "model/list":
        result = {"data": [{"model": "visible", "displayName": "Visible", "hidden": False,
                            "supportedReasoningEfforts": [{"reasoningEffort": "high"}]},
                           {"model": "hidden", "hidden": True}]}
    elif method == "project/list":
        if mode in ("unknown", "no_projects"):
            result = {"unexpected": []}
        elif mode == "pages" and not params["cursor"]:
            result = {"data": [], "nextCursor": "next"}
        elif mode == "ambiguous":
            result = {"data": [project, dict(project, id="other-project")]}
        elif mode == "not_registered":
            result = {"data": []}
        else:
            result = {"data": [project]}
    elif method == "project/read":
        assert params == project_id
        result = {"project": dict(project, id="different") if mode == "mismatch" else project}
    elif method == "thread/list":
        assert params["useStateDbOnly"] is True and ("cwd" not in params or params["cwd"])
        ids = params.get("includedThreadIds", [thread["id"]])
        if mode in ("unknown", "no_threads"):
            result = {"data": [{"id": thread["id"]}]}
        else:
            result = {"data": [thread] if thread["id"] in ids else []}
    elif method in ("project/update", "thread/name/set"):
        target = project if method == "project/update" else thread
        identity = project_id if target is project else {"threadId": thread["id"]}
        assert params == dict(identity, name=params["name"])
        if mode == "writer":
            respond(request, error={"code": -32600, "message": "thread-store conflict"})
            continue
        if mode == "stderr":
            print("active writer fixture-writer-diagnostic", file=sys.stderr, flush=True)
            sys.exit(1)
        if mode == "failed":
            respond(request, error={"code": -32000, "message": "fixture-writer-diagnostic"})
            continue
        if mode != "stale":
            target["name"] = params["name"]
            state.write_text(json.dumps(data), encoding="utf-8")
        result = {"project": dict(project, name=params["name"])} if target is project else {}
    else:
        raise AssertionError("unexpected RPC")
    respond(request, result)
