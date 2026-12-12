# 应用适配

## Codex

默认读取 `CODEX_HOME` 或 `~/.codex`。选择版本号最高的 `state_*.sqlite` 与 `thread_history_*.sqlite`，只读打开。检查项目表、桌面全局设置中的非项目 ID、显式关联和目录归属。多个版本共存且结果异常时，对照应用当前数据目录。缺表或缺字段时使用原生工具并保留待核验状态。

有 Codex 应用工具时，`list_threads` 使用本机 host、`mode=history` 和 `source=codex`，分别读取两种 archived 状态。对漏列记录用 `read_thread` 核对 ID、当前状态和最后一轮。正文来自可见用户消息及助手回复，附件只记录提示。原生读取需要处理所有轮次和条目分页。缺少历史库时可将原生导出保存为 UTF-8 Markdown，通过 `export ... --transcript <文件>` 导入。确认空记录可以传空文本文件和 `--empty`。旧版文件可能是压缩的 JSONL，切勿把整份原始运行日志作为正文公开。

用 `set_thread_archived` 指定本机、来源 codex、目标 threadId 和 `archived=true`。取消归档改为 false。验证单条结果和本机状态库标记。列表漏列时对照 `archived_sessions` 及按 ID 读取结果。若宿主缺少原生操作能力，保留云端备份，在 Codex 中继续归档并确认后再清理。避免直接改应用数据库。

## Google Antigravity

带 `--files` 时会备份该会话 brain 目录的全部普通文件，含隐藏的 .system 内容。先确认这符合备份范围。仅需最终产物时按明确文件清单另行备份，不执行整目录清理。

当前适配 `~/.gemini/antigravity/conversation_summaries.db`。按顶层记录和 `outside-of-project` 识别候选。只读搜索索引按步骤号、UTF-8 字节偏移重组文本。索引可能滞后或省略内容，结果标为 indexed text。要求完整正文时优先用原生可见消息导出并传 `--transcript`，若只能获得索引文本，标明局限并保留原件。旧版独立 .pb 或缺少索引的 .db 会列为 review，需人工核对并提供可读正文。按需用 `--native` 保存单会话 .db 作补充，恢复原会话仍依赖原应用支持。

在 Antigravity 内执行时使用其内置 Conversations API，参照当前版本的 conversations 技能。按 nextPageToken 遍历 ListConversations，包含已归档项，核对 parentConversationId、projectId、annotations.archived 及 runState。运行中的会话和归属冲突项保留。以下命令只更新指定会话的归档标记，并通过 GetConversation 回读。

```sh
python scripts/archive.py agy-archive --id "<目标ID>"
python scripts/archive.py agy-archive --id "<目标ID>" --undo
```

两条命令分别用于归档和取消归档。依赖当前 Antigravity 会话注入的 ANTIGRAVITY_LS_ADDRESS、ANTIGRAVITY_CSRF_TOKEN 及 ANTIGRAVITY_CONVERSATION_ID。脚本只连接本机回环地址。运行环境缺少连接信息时可在 Antigravity 内调用同一技能完成此步。无需复制或打印令牌。清理只涉及经明确授权、可再生且完整备份的独立产物。应用仍依赖的 brain 文件、.system、annotations、conversations、scratch 共用目录和状态库保留。不要用删除会话替代归档。
