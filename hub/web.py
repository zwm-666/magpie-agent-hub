import hmac
import json
import secrets
import threading
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .settings import HubError


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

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
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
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
            if size <= 0 or size > 1024 * 1024:
                return self.reply(413, {"error": "invalid_body_size"})
            args = json.loads(self.rfile.read(size))
            if not isinstance(args, dict):
                raise HubError("invalid_arguments", "参数必须是 JSON 对象")
            hub = self.server.hub
            if self.path == "/api/grant":
                agent = args.get("agent")
                hub.registry.get(agent)
                if agent not in hub.history.roots or not isinstance(args.get("allowed"), bool):
                    raise HubError("invalid_grant", "授权参数无效")
                hub.settings.grant(agent, args["allowed"])
                return self.reply(200, hub.status())
            if self.path == "/api/workspace":
                return self.reply(200, {"workspace": hub.add_workspace(args.get("path", ""), args.get("runtime_id", "local"))})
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


def serve(hub, port=0, open_browser=True, ready=None):
    import webbrowser
    server = LocalServer(hub, port)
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
