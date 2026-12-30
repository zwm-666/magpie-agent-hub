import json
import sys

from . import __version__

from .settings import HubError


def schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": False}


STRING = {"type": "string"}
PAGE = {"offset": {"type": "integer", "minimum": 0},
        "limit": {"type": "integer", "minimum": 1, "maximum": 200}}
TOOLS = [
    ("agents_list", "列出本机、已运行WSL/Ubuntu和Docker容器内的Agent、环境身份、能力与权限状态", schema({})),
    ("sessions_list", "列出已由本地用户授权的会话，不自动扩大权限", schema(dict(PAGE, agent=STRING), ("agent",))),
    ("session_read", "读取授权会话的公开消息；不返回私有推理或工具载荷", schema(dict(PAGE, session=STRING), ("session",))),
    ("message_send", "经选定环境的原生CLI发送明确请求；agent使用agents_list返回的完整目标ID，工作目录需对应环境的预先授权",
     schema({"agent": STRING, "message": STRING, "workspace": STRING, "session_id": STRING, "model": STRING},
            ("agent", "message", "workspace"))),
    ("job_poll", "读取本次任务的公开回复增量与状态",
     schema({"job_id": STRING, "after": {"type": "integer", "minimum": 0}}, ("job_id",))),
    ("job_cancel", "只取消本工具启动的指定 Agent 任务", schema({"job_id": STRING}, ("job_id",))),
]


def serve(hub, instream=None, outstream=None):
    instream = instream or sys.stdin
    outstream = outstream or sys.stdout
    initialized = False
    for line in instream:
        request = None
        try:
            if len(line) > 1024 * 1024:
                raise ValueError("request too large")
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("request must be an object")
            if "id" not in request:
                continue
            method, params = request.get("method"), request.get("params") or {}
            if method == "initialize":
                requested = params.get("protocolVersion")
                version = requested if requested in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25") else "2024-11-05"
                result = {"protocolVersion": version, "capabilities": {"tools": {}},
                          "serverInfo": {"name": "magpie-agent-hub", "version": __version__}}
                initialized = True
            elif method == "ping":
                result = {}
            elif not initialized:
                raise HubError("not_initialized", "请先执行 initialize")
            elif method == "tools/list":
                result = {"tools": [{"name": n, "description": d, "inputSchema": s,
                                     "annotations": {"readOnlyHint": n in ("agents_list", "sessions_list", "session_read", "job_poll"),
                                                     "openWorldHint": n == "message_send"}} for n, d, s in TOOLS]}
            elif method == "tools/call":
                try:
                    value = hub.call(params.get("name"), params.get("arguments") or {})
                    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": False}
                except HubError as exc:
                    result = {"content": [{"type": "text", "text": json.dumps({"code": exc.code, "message": str(exc)}, ensure_ascii=False)}], "isError": True}
            else:
                raise HubError("unknown_method", "不支持的 JSON-RPC 方法")
            response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
        except (ValueError, TypeError, AttributeError, HubError) as exc:
            response = {"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None,
                        "error": {"code": -32600, "message": str(exc)}}
        outstream.write(json.dumps(response, ensure_ascii=False) + "\n")
        outstream.flush()
