# FidelPDF Workspace Rules

## 防长连接断流规则（Chunked Streaming Rule）
- **严禁单回合超长流式输出**：当前网络环境对超过 90～120 秒的单次流式连接可能触发 `stream reading error: unexpected EOF` 断流并导致自动重试循环。
- **控制纯文本直接回复长度**：
  - 聊天框直接输出的纯文本回复严格控制在 **120 行 / 约 1500 字以内**（避免单次生成超过 2500 output tokens）。
  - 涉及长篇架构细化、完整 Schema 定义、多分支算法伪代码或长表格时，**禁止在聊天框一次性直出全文**：应改为**按模块分轮次讨论**，或**通过分段 `write_file` 落盘为设计文档/Artifact 后在回复中仅输出核心摘要与待确认决策点**。
- **分段写入长文件与计划文档（含 `/plan` Artifact）**：
  - 单次 `write_file` 或 `edit_file` 的写入内容严格控制在 **120 行以内**。
  - 编写超过 120 行的文档、代码或计划 Artifact 时，**必须分步执行**：第一步先用 `write_file` 创建骨架或前半部分，后续步骤用 `write_file`（`Append: true`）分段追加剩余内容。
  - **禁止在同一回合内并行发起多个长文件的 `write_file`**，必须逐个文件分步写入。

## 商业开源合规红线
- 核心引擎与生产依赖严格限定为商业友好协议（`Apache-2.0`、`MIT`、`MPL-2.0`、`BSD`、`OFL`），严禁引入任何 `AGPL-3.0` / `GPL-3.0` 组件或直接拷贝其源码。

## 修复记录与防冲突规则（Fix Log & Conflict Guardrails）
- **改前必查**：每次修复 Bug 或调整核心 Pass / 视觉 / 前端逻辑前，必须先查阅 `docs/FIX_LOG.md` 第一节「高频冲突红线」，确认新改动不会破坏既有不变量（如跨通道缩放一致、span 子集收集顺序、`bg_is_flat` 快路径、`_NON_LATIN_SCRIPT_RE` 等）。
- **改后必记**：每次修复完成后，必须在 `docs/FIX_LOG.md` 第二节追加一条 `FIX-NNN` 记录（包含：日期、现象/样例、根因、修改文件、防冲突要点、回归测试名）；如引入新的全局不变量或踩坑规则，同步补充到第一节「高频冲突红线」。
- **修完即提交（ID 绑定）**：每次修复验证通过并更新 `docs/FIX_LOG.md` 后，必须立即执行一次本地 `git commit`（仅 `git add` 本次修复涉及的代码、测试与 `docs/FIX_LOG.md`，严禁暂存 `.env*` 或无关改动；不主动 `git push`）。提交信息首行严格以台账 ID 开头，格式为 `FIX-NNN: <一句话摘要>`（或批量 `FIX-AAA~BBB: <摘要>`），后续可直接通过 `git log --oneline --grep="FIX-NNN"` 或 `git revert` 精确回溯。
- **问题样卷必入回归门禁**：每次用户反馈新的 PDF 排版、渲染或翻译问题，在修复验证后，**必须**将该 PDF 及对应问题页码、目标语言（必要时含 `translate_images`）加入 `corpus/golden_manifest.json`（若 `corpus/` 尚无此原件，先归档至对应分类目录），刷新 `corpus/golden_baseline.json` 并跑通 `./scripts/gate.sh l2-only`；如问题涉及前端/接口/单测，同步补齐对应单元测试。
- **测试隔离**：凡断言 mock LLM 调用次数的用例，必须隔离 `FIDELPDF_TM_PATH` 与 `load_dotenv_file`，避免本地 `.env` 的 SQLite 缓存掩盖测试结果。
