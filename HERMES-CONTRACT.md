# Hermes 原生接口核对

核对对象为开发环境已安装源码，不包含用户配置、凭据或真实会话。安装元数据为 hermes-agent 0.21.3。下列路径均相对于 Hermes 源码根目录。

主代理再次读取并核对了以下契约：

- hermes_cli/_parser.py:239：chat --query-file PATH，使用 - 从 stdin 读取。
- hermes_cli/_parser.py:277：--format stream-json，仅单次查询模式，不兼容 TUI。
- hermes_cli/_parser.py:280：--resume SESSION_ID。
- hermes_cli/_parser.py:283：--no-restore-cwd 可防止续聊自动切换到记录目录。
- hermes_cli/stream_json.py:37：system/init 包含 session_id。
- hermes_cli/stream_json.py:56：type=text 为公开文本增量。
- hermes_cli/stream_json.py:89：type=result 包含 session_id、exit_code、完整公开 text，可带 error。
- persistence/sqlite/_schema_ddl.py:192：sessions 的必要公开元数据字段。
- persistence/sqlite/_schema_ddl.py:264：messages 的 role/content/timestamp/active/display_order 与独立 reasoning 字段。

本插件调用方式：

    hermes chat --query-file - --format stream-json
    hermes chat --query-file - --format stream-json --resume <SESSION_ID> --no-restore-cwd

仅在当前环境的 chat --help 确认参数后启用发送，不凭本机源码推定另一台容器或 Ubuntu 的版本也兼容。若旧版本没有 --no-restore-cwd，则禁用续聊，避免恢复到与面板所选目录不同的旧工作目录。

数据库使用 HERMES_HOME/state.db，连接 mode=ro、PRAGMA query_only=ON。不 SELECT system_prompt、model_config、reasoning、reasoning_content、reasoning_details、api_content、工具调用参数或账户字段。

源码还提供 hermes-acp，支持 initialize、session/new、session/load、session/prompt、session/cancel 等 JSON-RPC 方法。本版本选择已经明确的 CLI JSONL 路径，不同时引入第二套会话执行状态机，也不声称已经实现 ACP。

只读子代理在受限宿主进程中运行 Hermes 帮助时遇到 install.lock 不可写错误，因此其帮助文本结论来自源码。主面板始终按实际运行账户重新探测能力；遇到此错误必须保留禁用状态，不修改安装锁权限或提升 Agent 权限。
