# Magpie Agent Hub

一个仅在本机运行的 Agent 会话面板，另提供可注册到 Magpie Library 的 stdio MCP 服务。运行时只使用 Python 3.9+ 标准库，不需要 npm 安装、前端构建或 API Key。

采用 [MIT 许可证](LICENSE)。支持本机、已运行的 WSL/Ubuntu 和 Docker 容器；具体能力与限制见下表。Magpie 接入步骤见 [使用指南](docs/MAGPIE.md)。

本项目没有声明 Magpie 第三方 UI 插槽。实机 Magpie 0.1.7940 的帮助确认了本地 MCP 接口，但没有提供独立的第三方 Sessions 页面 SDK。因此当前交付形式是**本地浏览器面板 + MCP 适配器**，不是内置 Sessions 页的新标签。

## 启动

在项目目录执行：

    python run.py doctor
    python run.py web

或者运行 start.ps1。Windows 可指定实际安装的 Python 路径：

    .\start.ps1 -Python 'C:\Python39\python.exe'

面板启动后自动打开带本次本地访问凭证的链接，只绑定 127.0.0.1。首次随机选择端口，后续优先复用上次端口，便于保留浏览器中的主题；端口被占用时回退到随机端口。不要将完整启动链接发给别人。终端 Ctrl+C 关闭服务，并取消本面板仍在运行的子进程。

1. 选择 Agent。安装位置可检测，但当前 CLI 帮助必须确认发送参数后才允许发送。
2. 浏览历史前，在面板明确授权所显示的历史根目录。此授权与 Magpie Sessions 授权独立，不会自动开启 Magpie 的全局历史读取。
3. 添加已存在的绝对工作目录。Agent 将在这个目录启动，沿用其原生模型、账户、系统指令与工具权限。
4. 新建对话，或选择历史会话继续。消息通过 stdin 发给原生 CLI，回复从公开事件读取。

## 外观、项目与原生模型

- 用户与 Agent 使用不同头像、身份标签、对齐和气泡样式；消息代码块按纯文本安全显示。
- 可切换预设主题或跟随系统，并选用本地背景图片。外观保存在当前浏览器，不上传背景图片。
- 侧栏可收起或展开；Agent 旁的“⋯”按运行环境与 Agent 单独保存显示目标，默认显示已安装目标。隐藏只影响本面板，不卸载 CLI，也不修改 Magpie MCP 分配。运行中目标需先停止或完成。
- 本机 Codex 授权后优先按官方 project/list 排序，读取会话对应项目、分区和桌面端可见的置顶与手动排序。桌面文件 .codex-global-state.json 只投影分组所需字段。无原生关联时按已知项目根目录匹配，其他历史放入“未分组”。WSL、Docker、Claude Code 和 Hermes 只使用各自环境的可用信息。
- 项目旁的“＋”新建对话。工作目录与历史权限分开授权。受支持的 Codex 单根项目和会话可用“⋯”重命名，写入原生接口后回读确认。不移动目录，不改写桌面状态文件。原生置顶只读，折叠状态由本面板管理。
- 模型下拉读取目标环境原生可用的模型元数据。默认“沿用原生配置”，不覆盖原生默认或续聊保存的模型。显式选择后才传递原生 --model 参数，不修改全局配置。
- 已适配 Codex CLI 0.180.0 和 0.180.0-alpha.5.1 的 app-server。使用可用的 model/list 和模型支持的推理档位，接口不可用时回退到原生缓存。续聊未读到模型时显示“沿用原生配置”。其他 Agent 默认保留各自配置。
- 输入栏“＋”可以添加图片、文本或授权工作目录。支持拖入文件和粘贴截图。最多 6 个附件，共 6 MiB。PNG、JPEG 和 WebP 仅交给支持 --image 的 Codex 命令，在目标环境创建临时文件，任务结束清理。UTF-8 文本和代码（单个最多 256 KiB）会附在消息中，合计不超过 100000 字符。请只选愿意发给目标 Agent 的文件。
- 正在其他窗口写入的会话不会被抢占。失败保留输入，等原窗口释放后可手动重试。查询断线时使用“恢复查询”，不会再次发送。
- “刷新状态”重新探测运行环境和 CLI 帮助，可从短暂的探测失败中恢复。缺少安装、依赖、登录或原生模型配额仍需在对应环境修复。

## 能力矩阵

| Agent | 安装检测 | 历史 | 新建/续聊 | 回复增量 | 说明 |
|---|---|---|---|---|---|
| Codex | PATH、显式路径、已知 npm 入口 | 授权目录中的 session_meta/response_item JSONL | 原生 exec / exec resume，版本帮助确认后启用 | 按公开 agent_message 事件显示 | 不接管活动终端；新格式数据库历史尚未适配 |
| Claude Code | PATH、.local/bin、显式路径、已知 npm 入口 | 授权 projects 目录中的 JSONL | 原生 --print / --resume，版本帮助确认后启用 | text_delta 与完整消息快照 | 没有可执行 CLI 时只读历史 |
| Hermes | PATH、显式路径 | 授权根目录中的 state.db，只读查询公开列 | chat --query-file - --format stream-json / --resume，版本帮助确认后启用 | text 与 result 快照 | 安装状态或锁权限不满足时明确禁用 |
| Gemini CLI / OpenCode / Pi | PATH、显式路径 | 未适配 | 未适配 | 未适配 | 明确显示能力不支持，不伪装成通用控制接口 |

未知 Agent 不能靠目录存在就自动具备续聊能力。增加适配器时，需要原生协议、历史格式与合成测试。该版本不能声称检测了整台计算机上的所有 Agent。

## Windows、WSL/Ubuntu 与 Docker

面板以运行环境作为第一层选择，而不是把 Windows PATH 当作整台机器。

- 本机：使用宿主机原生 CLI 和本机路径。
- WSL：发现当前已运行的发行版，分别探测各自的 codex/claude/hermes 等 CLI。通过 wsl.exe --distribution <发行版> --exec 调用，工作目录在发行版内部校验。
- Docker：发现正在运行的容器，以容器 ID 固定身份，显示容器名称。通过 docker exec -i --workdir <容器目录> <ID> 调用容器里的原生 CLI；不复制登录状态，不挂载额外目录。

历史授权、工作目录和会话 ID 均绑定运行环境。例如 Windows 的 codex 和 Ubuntu 的 codex 是两个不同目标；授权本机历史不会授权 Ubuntu，更不会授权同名容器。容器重建产生新 ID 后需要重新授权。

WSL/容器工作目录必须填写该环境内的绝对路径，例如 /home/me/project 或 /project。不能把 Windows 的 C:\project 不经转换就传进 Linux。环境中的模型、登录和 provider 配置沿用原样，不复制宿主机 API Key。

新进程只能获得该环境实际提供给它的环境变量。另一个交互终端中临时 export 的变量不会自动跨进程复制；请用目标 Agent 原生支持的持久登录或配置。面板不会读取另一个终端的进程环境来提取密钥，也不会自动执行用户 shell 启动脚本。

每次启动面板时发现运行环境；新启动或重建环境后可点击“刷新状态”，MCP 则需重启。不会自动启动停止的 WSL 发行版或容器，也不会自动安装依赖。当前适配要求 Linux 环境有 Python 3，才能用固定的只读工作器读取历史、校验目录和管理取消。缺少 Python 时仍可检测 CLI，但明确禁用发送与历史读取，避免留下无法管理的进程。

取消会通过同一环境中的独立控制请求，终止本面板创建的 Linux 进程组，然后关闭宿主机传输进程。仅停止 docker.exe 或 wsl.exe 不被视为可靠取消。临时进程控制记录位于该环境的系统临时目录 magpie-agent-hub-<uid>，内容只含本次 PID/启动标识，正常结束时清除，不保存消息或凭据。

取消请求等待原环境的终止确认。没有确认时返回 cancel_unconfirmed，并在面板显示“取消未确认”，不会声称已停止。此时保留本次取消标记以阻止延迟启动；需要在原环境核对后再清理该任务控制记录。已经完成的任务返回 already_finished，不伪装成取消成功。

Codex 已归档会话、Claude 子代理内部会话、被删除会话、仅存在于云端的会话，以及桌面端独有且没有 JSONL 的新数据库格式不保证可见。实时接管其他 GUI 或终端会话不在该版本能力内。请避免同时在原生终端与面板续聊同一会话。

Hermes 历史只显示公开、未隐藏、未归档的普通会话。内部 tool/subagent/cron 等运行不作为普通对话展示；隐藏、model_only、压缩摘要与 steer 内部载荷不返回。单个物理会话中按显示顺序去重，但未重建跨压缩轮转的完整 lineage；界面明确提示此限制，完整历史仍以原生 Hermes 为准。

## 路径配置

自检列出已检测的 CLI 和历史路径。没有可执行程序时不会扫描整个磁盘。可明确指定官方程序与历史根目录，例如：

    python run.py configure --agent claude --executable 'C:\Tools\claude.exe'
    python run.py configure --agent hermes --history-root 'D:\ai_models\hermes'
    python run.py configure --workspace 'D:\my_project'

路径配置只写本插件 settings.json，不改任何 Agent 或 Magpie 配置。更改路径后重启面板。默认设置位置为 %LOCALAPPDATA%/magpie-agent-hub/settings.json；可用全局参数 --config 指定其他 JSON 文件。

面板与 MCP 默认共用上述设置文件。历史授权、撤销与新增工作目录会由已运行的另一进程重新检查；如果使用 --config，两个入口必须指定同一个文件。修改 CLI 或历史根目录后仍需重启。

Windows 的 .cmd/.bat 不会被直接执行。已知 Codex/Claude npm 入口可解析为绝对 Node.js + JS 路径；无法安全解析的 shim 显示为未接入，请配置真正的官方可执行程序。

## 注册到 Magpie

先预览：

    .\install-magpie.ps1 -Python 'C:\Python39\python.exe'

确认后执行：

    .\install-magpie.ps1 -Python 'C:\Python39\python.exe' -Apply

脚本使用实机帮助中存在的命令：

    magpie library mcp add magpie-agent-hub <绝对Python路径> agents=none timeout=120 call-timeout=90 --local -- <绝对run.py路径> mcp
    magpie library mcp show magpie-agent-hub

默认 agents=none，避免未经选择把历史工具分发给所有 Agent。注册后在 Magpie Library 中只对需要的 Agent 启用。--local 将此配置限制在当前电脑，不通过同步和备份传播。该项目不会调用模型供应商 API，也不会改变 Magpie 的模型网关设置。

MCP 工具：agents_list、sessions_list、session_read、message_send、job_poll、job_cancel。MCP 不提供扩大历史权限或授权工作目录的工具；这些操作必须由本地用户在面板或 configure 命令中完成。对外提供 MCP 工具会让被启用的 Agent 在已授权范围内读历史、启动其他 Agent，应只在用户明确要求时调用，避免自动跨 Agent 转发整段会话。

原生 MCP 配置等价于：

    {"mcpServers":{"magpie-agent-hub":{"command":"<绝对Python路径>","args":["<绝对run.py路径>","mcp"]}}}

安装脚本默认只预览；仓库测试不自动修改宿主机 Magpie Library。实际注册应以当前 Magpie CLI 返回结果为准。

## 卸载

    .\uninstall-magpie.ps1
    .\uninstall-magpie.ps1 -Apply

前一个命令仅预览，后一个只移除 magpie-agent-hub MCP 入口。停止面板后，可自行移走源码目录。插件设置保留在上述本地设置目录，便于恢复；卸载不会删除 Agent 原生历史、账户或项目。

## 权限与数据流

- 面板不直接请求模型 API，不新增模型中转。模型网络请求由目标 Agent 根据原有配置发出；用户已有的 Pirten/Magpie 等 provider 路由保持原样。
- 不读取 auth.json、账户导出或密钥文件。插件自身只保存本地授权和路径；消息留在运行内存中，持久历史由原生 Agent 负责。
- 历史正文需要独立明确授权。默认只检查已知目录是否存在，不递归扫描整盘或其他用户。
- HTTP 检查 Host、Origin、SameSite/HttpOnly 本地 Cookie，禁用跨域访问，使用 CSP 与 textContent，防止网页内容启动本地命令或注入脚本。
- 可执行程序由 PATH 或本地 configure 选择，不接受网页传入命令。参数数组 + shell=False，用户消息走 stdin。会话 ID 严格验证；历史读取限制在授权根目录。
- Windows Job Object / POSIX 进程组只管理本面板启动的进程树。取消不向其他终端进程注入输入。
- 工具审批沿用原生 CLI。非交互 CLI 无法弹出审批时会报告失败；本项目不会自动关闭审批、绕过沙箱或提升为管理员。
- 面板进程使用当前用户权限。它不是操作系统沙箱，也不能阻止目标 Agent 使用自己已有的文件和网络权限。

## 自检与测试

    python run.py doctor
    python -m unittest discover -s tests -v
    node --check hub/static/app.js

自检只探测已运行环境的路径、CLI 帮助和插件元数据，不发送模型请求。它还只读查询 magpie sessions read，以便区分 Magpie 与本插件的授权状态。

测试全部使用合成 JSONL、SQLite（若该适配器启用）、模拟 CLI 和本地 HTTP/stdio，不发送真实模型请求。覆盖授权、撤销、Unicode、损坏记录、分页、路径/参数注入、私有内容过滤、发送、续聊、取消和 MCP 协议。Windows 无符号链接权限时对应测试会明确跳过，并在 Linux 容器补验。

本机实测结果与仍需验证项记录在 VALIDATION.md。真实账户新建/续聊需要用户明确发送一条消息后验收，不能用合成测试冒充真实模型成功。
