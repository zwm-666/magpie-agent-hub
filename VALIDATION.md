# Magpie Agent Hub 验证记录

## 开源发布复核

- 发布前在 Windows Python 3.9.9 重新运行完整测试：52 项，9 项跳过，整体 OK。
- `node --check hub/static/app.js` 与 `git diff --cached --check` 通过。
- 发布文件检查未发现访问链接、已知密钥格式或开发者本地账户路径。`.runtime`、日志、数据库、原生历史和本地交接记录不入库。
- 已添加 Windows/Linux、Python 3.9/3.12 的 GitHub Actions；云端结果以仓库 Actions 页面为准。
- 再次只读核对本机 Magpie MCP 注册存在，仍为 `agents=[]`；此次发布不改变分配或历史权限。

## 实际环境

- Windows 宿主机，Python 3.9.9。
- Docker 开发容器 codex-magpie-work，Python 3.11.2，Linux。
- Magpie 0.1.7940，本机 CLI 支持 library mcp add/show/rm 与 --local。
- Windows 检测到 Codex 及 Hermes；Claude Code 未找到可执行 CLI。
- Docker 检测到 codex-magpie-work、codex-selection-work。前者检测到 /opt/codex/bin/codex.js，经容器 Node.js 调用。
- 本次没有运行中的用户 WSL/Ubuntu 发行版。不会自动启动 WSL 或停止的容器。

## 自动验证

Windows 执行：

~~~powershell
python -m unittest discover -s tests -q
node --check hub/static/app.js
~~~

结果：52 项测试，43 项通过，9 项按平台或权限跳过；整体 OK。跳过项为 Linux 进程组监督、Linux 路径工作器测试，以及宿主机无权限创建的符号链接。

Linux 容器执行：

~~~powershell
docker exec -w /project/agent-hub-direct-20261229 codex-magpie-work python3 -m unittest discover -s tests -q
~~~

结果：52 项全部通过，无跳过。Windows 跳过的远端进程组、符号链接与只读工作器行为均在此补验。

覆盖：明确历史授权与即时撤销、跨进程授权同步、工作目录隔离、Codex/Claude/Hermes 公开消息过滤、分页、损坏 JSONL、参数化 SQLite 查询、隐藏会话按 ID 拒绝、Unicode stdin、原生会话 ID 续聊、并发锁、取消及其未确认状态、HTTP Host/Origin/认证、MCP stdio 协议。

## 真实 Docker 传输

Windows 执行：

~~~powershell
python scripts/verify_container.py --label <开发容器名> --source <容器中的源码绝对路径>
~~~

实际经过 Docker CLI、容器内固定只读工作器与远端监督进程，不使用模拟的 docker 命令。以下验收全部通过：

1. 合成 JSONL 历史查询；私有阶段的合成标记被过滤。
2. 中文和 emoji 消息经 stdin 发给容器 fake CLI。
3. 使用返回的原生会话 ID 继续第二轮合成对话。
4. 取消等待容器端确认，任务最终状态为 cancelled。

测试只在独立 transport-settings.json 中授权合成目录，不扩大正式面板权限。

## 正式 MCP 与面板

- 已执行 install-magpie.ps1 -Apply，并通过 magpie library mcp show magpie-agent-hub 核对实际注册内容。
- 注册命令为本机 Python 的绝对路径，参数为当前源码目录下 run.py mcp。
- 本机限定，agents=[]，启动超时 120 秒，工具调用超时 90 秒。尚未向任何 Agent 分发。
- 通过注册使用的真实 stdio 命令完成 initialize、tools/list、agents_list 及未授权 sessions_list 验证。
- 六个工具均可发现：agents_list、sessions_list、session_read、message_send、job_poll、job_cancel。
- 正式设置中全部真实历史授权关闭。未授权读取返回 history_denied，未读取真实历史正文。
- 最终正式面板 HTTP 200，运行环境身份与 MCP 返回一致；面板与 MCP 使用同一默认设置文件。
- 浏览器中的离线面板完成了选择历史、输入中文消息、续聊、显示合成回复的完整流程。
- 浏览器中的正式面板检查了本机与 Docker 切换、独立工作目录及容器历史授权提示，保留了可用标签。

## 明确未验证与限制

- 没有发送真实模型请求，没有验证原生 CLI 当前登录、配额、Pirten/其他 provider 的在线状态。原有登录问题不能据此视为已修复。
- WSL 已有发现、参数封装和身份隔离测试，尚未进行真实 Ubuntu/WSL 传输验收。
- Claude 未安装时不启用发送。Gemini/OpenCode/Pi 目前只检测安装，不提供历史或聊天适配。
- Hermes 历史为 public-single-session，只提供单个物理会话的公开消息投影。跨压缩轮转的完整 lineage 仍以原生 Hermes 为准。
- 不接管其他终端或 GUI 中已经运行的对话。续聊通过新建原生 CLI 进程完成；避免同时在两个入口续聊同一会话。
- Linux 取消保证作用于本工具创建并监督的进程组。进程自行 setsid 或脱离该组的行为不在保证内。
- 交付是本地浏览器面板与 Magpie MCP 适配器；未确认 Magpie 第三方 Sessions UI SDK，不声明已经嵌入其内置 Sessions 页面。
- 未把真实对话、账户配置、密钥或本地访问凭证放入源码包。
