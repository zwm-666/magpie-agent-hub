# 在 Magpie 中使用 Agent Hub

Agent Hub 提供本地浏览器面板和 stdio MCP 工具。它不会向 Magpie 内置 Sessions 页面添加标签，也不提供新的模型网关。

## 1. 下载并启动

需要 Python 3.9+。请先安装你要使用的 Agent CLI，并在它所在的环境完成原生登录。

```powershell
git clone https://github.com/zwm-666/magpie-agent-hub.git
cd magpie-agent-hub
python run.py doctor
python run.py web
```

浏览器会打开本次运行的本地面板。首次随机分配端口，后续优先复用；端口占用时回退随机端口。完整启动链接含访问凭证，请勿分享。关闭启动终端中的进程会停止面板。

## 2. 授权目标和目录

1. 在面板选择运行环境：本机、已运行的 WSL/Ubuntu 发行版或 Docker 容器。
2. 选择 Agent，检查其发送与续聊能力。
3. 在输入框下方点“＋”，选择“授权工作目录”，或从目录列表选择原生项目并确认。填写这个环境内已存在的绝对工作目录。Windows 使用 `C:\project`；Ubuntu/容器使用 `/home/me/project` 或 `/project`。
4. 如需浏览旧会话，在面板授权该目标显示的历史根目录。新建对话不要求授权旧历史。

授权按“运行环境 + Agent”隔离。插件授权与 Magpie 的 Sessions 权限独立。MCP 不能替用户扩大授权。面板与 MCP 默认共用本机插件设置；CLI 或历史根目录修改后需要重启。

侧栏顶部可以收起或展开。Agent 旁的“⋯”用于选择当前环境中显示哪些 Agent，默认显示已安装目标；设置按完整目标 ID 保存在浏览器。该选项不改变 Magpie Library 中的 MCP 分配。

同一菜单可换主题或本地背景。本机 Codex 优先读取原生项目顺序、标题和可用的桌面置顶信息。工作目录没有授权时，仍可浏览已授权的历史。项目旁“＋”新建，支持原生改名的项目或会话旁“⋯”改名。写入成功后回读原生记录；在原客户端中刷新即可核对。

输入框右下方选择模型与该模型支持的推理档位。Codex 优先使用原生 model/list，缺少接口时回退到可见缓存；Claude Code 和 Hermes 沿用原生配置。左下方“＋”选择文件，也可拖入或粘贴图片。文本会附在消息中，图片需支持 --image。输入任务后 Enter 发送，Shift + Enter 换行。出现写入冲突时，先在原窗口结束该会话。断线时点“恢复查询”，不必重发。

## 3. 将 MCP 注册到 Magpie

在 Windows PowerShell 的源码目录中执行。`-Python` 必须能解析到实际 Python 可执行程序：

```powershell
.\install-magpie.ps1 -Python python
.\install-magpie.ps1 -Python python -Apply
magpie library mcp show magpie-agent-hub
```

第一条仅预览，第二条注册。若 `python` 指向 Windows 商店占位程序，请将参数改为真实 Python 的绝对路径。

注册默认 `agents=none`，并用 `--local` 限定本机。打开 Magpie **Library**，找到 MCP 条目 **magpie-agent-hub**，只为需要的 Agent 启用。具体按钮名称随 Magpie 版本变化，以当前界面为准。

也可通过 Magpie CLI 只分配给 Codex：

```powershell
magpie library mcp agents magpie-agent-hub codex
magpie library mcp show magpie-agent-hub
```

`agents` 命令会替换此 MCP 的 Agent 分配列表。取消分配使用 `magpie library mcp agents magpie-agent-hub none`。

需要手动配置 stdio 的客户端可填写：

```json
{
  "mcpServers": {
    "magpie-agent-hub": {
      "command": "<Python 可执行程序的绝对路径>",
      "args": ["<源码目录的绝对路径>/run.py", "mcp"]
    }
  }
}
```

Python 和源码路径必须在运行 MCP 的主机中存在。若 Magpie 在 Windows 上运行，填写 Windows 路径；访问 Ubuntu 或容器由插件完成。

## 4. 在 Magpie 对话中调用

向已启用此 MCP 的 Agent 发送明确要求，例如：

> 请使用 magpie-agent-hub 的 agents_list，列出可用运行环境和 Agent，暂时不要读取历史或发送消息。

确认目标及工作目录后，再要求：

> 请向刚才确认的 Codex 目标发送“检查这个项目的目录结构”，使用我已授权的工作目录。通过 job_poll 获取结果，直到任务结束。

工具与用途：

| 工具 | 用途 |
|---|---|
| `agents_list` | 返回完整目标 ID、环境和能力 |
| `sessions_list` | 列出指定目标已授权的历史 |
| `session_read` | 读取所选会话的公开消息 |
| `message_send` | 使用原生 CLI 新建或续聊 |
| `job_poll` | 获取任务状态和公开回复 |
| `job_cancel` | 取消插件启动的任务 |

调用 `message_send` 时，`agent` 使用 `agents_list` 返回的完整 ID；`workspace` 使用对应环境已授权的绝对目录。续聊还需使用目标原生 `session_id`，不要把历史列表的内部标识直接当作原生 ID。

MCP 可用时，不要求浏览器面板一直打开；面板只在调整授权、目录或直接交互时需要。

## 常见问题

- **已注册却看不到工具**：检查 Library 中是否已为当前 Agent 启用 MCP，再刷新工具或重新进入对话。
- **`history_denied`**：在本地面板授权对应环境与 Agent 的历史目录。
- **目录不允许**：在面板添加对应环境内的现有绝对目录。
- **看不到 Ubuntu/容器**：先自行启动目标环境，再点击面板“刷新状态”或重启 MCP。Linux 环境还需 Python 3。
- **Agent 无法发送**：检查其原生 CLI 安装、帮助参数、登录、配额和网络。插件不会修复原生登录或审批通道。
- **想接管另一个终端的活动对话**：当前版本通过新建原生 CLI 进程续聊，不向现有终端注入输入。避免两处同时续聊同一会话。

模型请求由目标 Agent 按原配置发出。MCP 调用时，所选会话内容会返回给调用工具的 Magpie Agent；请只读取你愿意提供给该 Agent 的内容。
