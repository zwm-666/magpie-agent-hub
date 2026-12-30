# Magpie Agent Hub 验证记录

## 0.3.0 更新验收

- Linux Docker 107 项全部通过，Windows Python 3.9 通过 93 项、跳过 14 项。Node 额外复核最终侧栏与输入区行为，覆盖模型继承、跨项目归属、断线恢复和写入冲突下的草稿保护。
- Windows 本机官方 Codex 实测 project/list、model/list 及会话模型元数据，正式面板验证新建和续聊均声明 --image、--effort、--model。没有给真实模型发送新消息。
- 经真实 Docker 通道验证合成 CLI 中文、续聊、图片传输和取消。隔离 Codex app-server 的单根项目改名和独立回读成功。真实会话改名未完成验证。
- 浏览器在 1280×720 下检查了合成项目与置顶、消息对齐、会话模型和写入冲突草稿。390×844 发现输入栏挤压后调整换行，浏览器重连超时，修复后窄屏、系统文件选择器和背景恢复尚未复验。
- 桌面可读的置顶和顺序取决于原生版本。没有同步原客户端的展开状态、云端独有项目或 Claude/Hermes 的模型菜单。WSL 未在本次实机复测。

## 0.2.0 更新验收

- Windows Python 3.9：88 项测试，76 项执行通过，12 项因 Linux 专用路径、进程组或符号链接权限跳过。端口占用回退测试发现 Windows 地址复用差异，修复为独占绑定后完整复验通过。
- Docker Linux Python 3.11：88 项全部通过，无跳过，包括独立源码 worker、符号链接拒绝、原生标题重命名、原生模型投影、刷新恢复、模型白名单与端口复用。
- 两路容器原生 Codex 完成前端和后端审查修复，实际集成 15 个文件；新增 14 项后端回归。开发沙箱禁止套接字导致的 3 项测试限制，已由独立验收进程在容器内完整补验。
- Windows 经真实 Docker CLI 完成合成历史、原生标题元数据、原生模型缓存投影、显式模型参数发送、原生会话 ID 续聊和远端取消确认；不以合成回复冒充真实模型结果。
- 本机 Codex 经插件完成一次真实最小请求，公开回复“连接成功”。请求明确禁止调用工具和读取项目文件。
- 容器 Codex 的真实最小请求返回 `Not logged in`。本插件没有复制宿主机凭据，也没有改变 Pirten/provider、沙箱或审批配置。容器真实模型连通仍待该环境的原生认证。
- 本机 Codex 模型列表从原生缓存读取，最新验收过滤隐藏模型后投影出 14 项（此前未过滤 hide/none 状态时为 18 项）；该数量属于当前机器，不是代码中的固定模型表。未验证这些候选模型各自的在线额度。
- 浏览器离线验收通过：用户右侧与 Agent 左侧身份、原生标题、项目分组、深海蓝主题、模型选择后的合成发送、Agent 显示开关、桌面与窄屏侧栏折叠。修复了侧栏 CSS 污染回复文字颜色和桌面折叠后无法展开的问题。
- 本地背景选择已实现格式、大小和存储配额检查；容器 Codex 补充了读取失败重选、存储失败恢复及异步覆盖保护，并通过 DOM 模拟验证。文件选择器实测因浏览器连接过期中断；本轮恢复连接仍超时，Windows UI 后备遇到用户正在操作同一窗口，未继续干扰。未声称最新版背景选择、刷新恢复或页面视觉已通过真实浏览器验收。
- 正式面板已重启加载容器 Codex 的新后端，HTTP 状态确认本机 Codex 可发送、14 个可见模型候选，保留既有 3 项历史授权。

下文保留 0.1.0 发布时的环境与验证记录。

## 开源发布复核

- 发布前在 Windows Python 3.9.9 重新运行完整测试：52 项，9 项跳过，整体 OK。
- `node --check hub/static/app.js` 与 `git diff --cached --check` 通过。
- 发布文件检查未发现访问链接、已知密钥格式或开发者本地账户路径。`.runtime`、日志、数据库、原生历史和本地交接记录不入库。
- 已添加 Windows/Linux、Python 3.9/3.12 的 GitHub Actions；云端结果以仓库 Actions 页面为准。
- 再次只读核对本机 Magpie MCP 注册存在，仍为 `agents=[]`；此次发布不改变分配或历史权限。

## 实际环境

- Windows 宿主机，Python 3.9.9。
- Docker 开发容器 codex-magpie-work，Python 3.11.2，Linux。
- Magpie 0.1.7940，本机 CLI 支持 library mcp add/show/rm 与 --local；本轮只读帮助复核确认 library mcp agents 的分配语法，未改变分配。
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

- 0.1.0 发布时未发送真实模型请求；0.2.0 本机 Codex 的真实请求已通过。容器认证、各模型额度和其他 Agent 的在线状态仍未验证成功。
- WSL 已有发现、参数封装和身份隔离测试，尚未进行真实 Ubuntu/WSL 传输验收。
- Claude 未安装时不启用发送。Gemini/OpenCode/Pi 目前只检测安装，不提供历史或聊天适配。
- Hermes 历史为 public-single-session，只提供单个物理会话的公开消息投影。跨压缩轮转的完整 lineage 仍以原生 Hermes 为准。
- 不接管其他终端或 GUI 中已经运行的对话。续聊通过新建原生 CLI 进程完成；避免同时在两个入口续聊同一会话。
- Linux 取消保证作用于本工具创建并监督的进程组。进程自行 setsid 或脱离该组的行为不在保证内。
- 交付是本地浏览器面板与 Magpie MCP 适配器；未确认 Magpie 第三方 Sessions UI SDK，不声明已经嵌入其内置 Sessions 页面。
- 未把真实对话、账户配置、密钥或本地访问凭证放入源码包。
