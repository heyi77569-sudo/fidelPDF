# FidelPDF Workspace Rules

## 防长连接断流规则（Chunked Streaming Rule）
- **严禁单回合超长流式输出**：当前网络环境对超过 90～120 秒的单次流式连接可能触发 `stream reading error: unexpected EOF` 断流并导致自动重试循环。
- **分段写入长文件与计划文档（含 `/plan` Artifact）**：
  - 单次 `write_file` 或 `edit_file` 的写入内容严格控制在 **120 行以内**。
  - 编写超过 120 行的文档、代码或计划 Artifact 时，**必须分步执行**：第一步先用 `write_file` 创建骨架或前半部分，后续步骤用 `write_file`（`Append: true`）分段追加剩余内容。
  - **禁止在同一回合内并行发起多个长文件的 `write_file`**，必须逐个文件分步写入。

## 商业开源合规红线
- 核心引擎与生产依赖严格限定为商业友好协议（`Apache-2.0`、`MIT`、`MPL-2.0`、`BSD`、`OFL`），严禁引入任何 `AGPL-3.0` / `GPL-3.0` 组件或直接拷贝其源码。
