# Agent Chat Archive

在 Codex 和 Google Antigravity 中盘点本机对话，把正文和独立工作文件备份到私有存储，验证后归档。支持中文指令、Google Drive 连接器、`gdrive` CLI 和 rclone。适合整理旧会话、释放磁盘空间及找回工作文件。

## 一键复制提示词

将下面整段内容复制到 Codex 或 Google Antigravity 的新对话中。

```text
帮我安装并使用这个对话归档 Skill：https://github.com/candy703/agent-chat-archive

适用于 Codex 和 Antigravity。请先盘点本机所有非项目对话，排除当前会话，生成每条对话的简介并统计可释放的磁盘空间。经我确认后，将对话正文及相关工作文件备份到 Google Drive，维护可检索的云端索引，校验备份完整性后归档对话并清理本地文件，确保后续可以恢复。全程使用后台 API 或代码操作，不使用网页自动化。
```

## 安装

需要 Git 和 Python 3.11 或更高版本。按使用的宿主选择安装位置，重启宿主或刷新技能列表。

**Codex**

```sh
git clone https://github.com/candy703/agent-chat-archive.git "$HOME/.codex/skills/agent-chat-archive"
```

**Google Antigravity**

```sh
git clone https://github.com/candy703/agent-chat-archive.git "$HOME/.gemini/config/skills/agent-chat-archive"
```

也可以将仓库放在项目的 `.agents/skills/agent-chat-archive/` 中。以当前宿主显示的技能目录为准。安装目录里的 `SKILL.md` 应直接位于技能根目录。更新时在该目录运行 `git pull --ff-only`。

## 使用

复制一条指令到相应应用。首次使用建议从盘点开始。

> 使用 agent-chat-archive 盘点这台电脑上的非项目对话。排除当前会话，列出一句话简介、可清理的独立目录大小和归属不明的旧会话。先只读检查。

> 把刚才选中的会话备份到我的私有 Google Drive。每条都写进可检索的总索引，核对 SHA-256，抽取一条测试恢复。成功后归档，保留本地工作文件。

> 从私有索引中找到我指定的会话，核验所有分卷，在新目录还原文件，并检查能否取消归档继续工作。

## 功能与限制

| 环节 | Codex | Google Antigravity |
| --- | --- | --- |
| 盘点 | 本地状态库、非项目标记、项目路径 | 会话摘要库、项目标记、父子关系 |
| 正文 | 可见用户与助手消息 | 按步骤重排的搜索索引文本，可能不完整 |
| 文件 | 可选独立工作目录 | 可选单会话 brain 产物或原生数据库快照 |
| 原生归档 | Codex 应用工具 | 宿主提供的 ConversationService |
| 恢复 | 两端均可离线校验和恢复 ZIP，原会话续聊取决于宿主历史 | 同左 |

Python 脚本支持盘点、打包、分卷、校验、传输和恢复。总索引与按授权清理由执行技能的助手负责。原生归档需要相应宿主提供接口。旧版数据库格式可能需要提供导出的 Markdown。所有正文和产物都应放入私有目录，尤其是含附件、密钥或工具数据的原生快照。不要把真实备份提交到本仓库。

[技能操作流程](SKILL.md) · [平台与版本说明](references/platforms.md) · [后台上传及恢复](references/transfer.md)

## 验证

在仓库根目录运行以下命令。测试使用合成数据和临时目录，安装了 rclone 时额外测试本地模拟远端的上传、重复执行与篡改检测。

```sh
python -B -m unittest discover -s tests -v
```
