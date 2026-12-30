import argparse
import json
import sys
import subprocess
from pathlib import Path

from .agents import NAMES
from .service import Hub
from .settings import HubError, Settings


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Magpie 本地 Agent 面板与 MCP；不增加模型中转")
    parser.add_argument("--config", help="仅包含本地授权与路径的 JSON 设置文件")
    sub = parser.add_subparsers(dest="action", required=True)
    web = sub.add_parser("web", help="启动仅绑定 127.0.0.1 的本地面板")
    web.add_argument("--port", type=int, default=0)
    web.add_argument("--no-open", action="store_true")
    web.add_argument("--ready-file", help="向指定文件写入本地启动链接；请勿分享")
    sub.add_parser("mcp", help="启动标准输入/输出 MCP 服务")
    sub.add_parser("doctor", help="仅探测 CLI 帮助与路径，不读取会话正文，不发送模型请求")
    config = sub.add_parser("configure", help="只写本插件设置，不改 Agent 或 Magpie 配置")
    config.add_argument("--agent", choices=list(NAMES))
    config.add_argument("--executable", help="明确指定官方 CLI 的绝对路径")
    config.add_argument("--history-root", help="明确指定此 Agent 的历史根目录")
    config.add_argument("--workspace", help="授权本插件启动 Agent 的工作目录")
    args = parser.parse_args()
    settings = Settings(args.config)
    if args.action == "configure":
        if args.executable or args.history_root:
            if not args.agent:
                parser.error("路径设置需要 --agent")
            for name, value in (("executables", args.executable), ("roots", args.history_root)):
                if value:
                    p = Path(value).expanduser()
                    if not p.is_absolute() or not p.exists():
                        parser.error("路径必须是已存在的绝对路径")
                    settings.data[name][args.agent] = str(p.resolve())
        if args.workspace:
            settings.add_workspace(args.workspace)
        settings.save()
        print("已保存本插件设置：" + str(settings.path))
        return
    hub = Hub(settings)
    try:
        if args.action == "doctor":
            manifest_path = Path(__file__).parent.parent / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            permissions = "Magpie CLI 未检测到"
            if hub.registry.magpie:
                try:
                    check = subprocess.run(hub.registry.magpie + ["sessions", "read"],
                                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                                           timeout=10, shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    permissions = check.stdout.strip()[:4000] if check.returncode == 0 else "Magpie 权限查询失败"
                except (OSError, subprocess.TimeoutExpired):
                    permissions = "Magpie 权限查询超时或无法启动"
            print(json.dumps(dict(hub.status(), python=sys.version.split()[0],
                                  manifest_valid=manifest.get("transport") == "stdio",
                                  integration="local-panel-and-mcp", settings_path=str(settings.path),
                                  history_permission_source="plugin-explicit-local-grants",
                                  magpie_sessions_permission=permissions),
                             ensure_ascii=False, indent=2))
        elif args.action == "mcp":
            from .mcp import serve
            serve(hub)
        elif args.action == "web":
            from .web import serve
            serve(hub, args.port, not args.no_open, args.ready_file)
    finally:
        hub.close()


if __name__ == "__main__":
    try:
        main()
    except (HubError, ValueError, OSError) as exc:
        print("Agent Hub: " + str(exc), file=sys.stderr)
        sys.exit(1)
