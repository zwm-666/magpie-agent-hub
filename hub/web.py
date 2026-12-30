import hmac
import json
import os
import secrets
import socket
import threading
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .settings import HubError


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, hub, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.hub = hub
        self.token = secrets.token_urlsafe(32)
        self.origin = "http://127.0.0.1:" + str(self.server_port)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        # URLs and bodies can contain conversation data. Do not log them.
        pass

    def reply(self, status, value, content_type="application/json; charset=utf-8", cookie=False):
        data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Connection", "close")
        if cookie:
            self.send_header("Set-Cookie", "hub=" + self.server.token + "; HttpOnly; SameSite=Strict; Path=/")
        self.end_headers()
        self.close_connection = True
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def check_host(self):
        return self.headers.get("Host") == "127.0.0.1:" + str(self.server.server_port)

    def authenticated(self):
        try:
            cookie = SimpleCookie()
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie["hub"].value if "hub" in cookie else ""
            return hmac.compare_digest(token, self.server.token)
        except (ValueError, TypeError):
            return False

    def do_GET(self):
        url = urlsplit(self.path)
        if not self.check_host():
            return self.reply(403, {"error": "invalid_host"})
        if url.path == "/bootstrap":
            token = parse_qs(url.query).get("token", [""])[0]
            if not hmac.compare_digest(token, self.server.token):
                return self.reply(403, {"error": "invalid_token"})
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", "hub=" + self.server.token + "; HttpOnly; SameSite=Strict; Path=/")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if not self.authenticated():
            return self.reply(401, {"error": "请使用启动终端给出的完整本地链接"})
        assets = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8")}
        if url.path in assets:
            name, mime = assets[url.path]
            return self.reply(200, (Path(__file__).parent / "static" / name).read_bytes(), mime)
        if url.path == "/api/status":
            return self.reply(200, self.server.hub.status())
        return self.reply(404, {"error": "not_found"})

    def do_POST(self):
        if not self.check_host() or self.headers.get("Origin") != self.server.origin:
            return self.reply(403, {"error": "invalid_origin"})
        if not self.authenticated():
            return self.reply(401, {"error": "authentication_required"})
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.reply(415, {"error": "json_required"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > (10 if self.path == "/api/call" else 1) * 1024 * 1024:
                return self.reply(413, {"error": "invalid_body_size"})
            args = json.loads(self.rfile.read(size))
            if not isinstance(args, dict):
                raise HubError("invalid_arguments", "参数必须是 JSON 对象")
            hub = self.server.hub
            if self.path == "/api/refresh":
                return self.reply(200, hub.refresh())
            if self.path == "/api/grant":
                agent = args.get("agent")
                hub.registry.get(agent)
                if agent not in hub.history.roots or not isinstance(args.get("allowed"), bool):
                    raise HubError("invalid_grant", "授权参数无效")
                hub.settings.grant(agent, args["allowed"])
                return self.reply(200, hub.status())
            if self.path == "/api/workspace":
                return self.reply(200, {"workspace": hub.add_workspace(args.get("path", ""), args.get("runtime_id", "local"))})
            if self.path == "/api/native-metadata":
                return self.reply(200, hub.native_metadata(args))
            if self.path == "/api/call":
                return self.reply(200, hub.call(args.get("name"), args.get("arguments") or {}))
            if self.path == "/api/shutdown":
                self.reply(200, {"stopping": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            return self.reply(404, {"error": "not_found"})
        except HubError as exc:
            return self.reply(400, {"code": exc.code, "error": str(exc)})
        except (ValueError, TypeError, KeyError):
            return self.reply(400, {"error": "invalid_request"})
        except OSError:
            return self.reply(500, {"error": "本地文件或进程访问失败，请检查权限"})


def make_server(hub, port=0):
    """Reuse a local port so browser theme preferences survive panel restarts."""
    state = hub.settings.path.parent / "web-port.json"
    remembered = 0
    if not port:
        try:
            if not state.is_symlink() and state.stat().st_size <= 1024:
                value = json.loads(state.read_text(encoding="utf-8")).get("port")
                if type(value) is int and 1024 <= value <= 65535:
                    remembered = value
        except (OSError, ValueError, AttributeError):
            pass
    try:
        server = LocalServer(hub, port or remembered)
    except OSError:
        if port or not remembered:
            raise
        server = LocalServer(hub, 0)
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        if not state.is_symlink():
            state.write_text(json.dumps({"port": server.server_port}), encoding="utf-8")
    except OSError:
        pass
    return server


def serve(hub, port=0, open_browser=True, ready=None):
    import webbrowser
    server = make_server(hub, port)
    url = server.origin + "/bootstrap?token=" + server.token
    if ready:
        Path(ready).write_text(json.dumps({"url": url, "pid": __import__("os").getpid()}, ensure_ascii=False), encoding="utf-8")
    print("Magpie Agent Hub · 仅本机访问\n" + url, flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        hub.close()
