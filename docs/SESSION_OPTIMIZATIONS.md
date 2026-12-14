# 本次会话优化清单（供外部评审）

> 日期：2026-12-14 · 基线：FidelPDF 既有 110 个用例全绿 · 结果：**161 个用例全绿**
> 范围：译文回贴链路梳理 → 全局字号一致性求解器落地 → CJK 断行/术语/上标三项质量修复 → 外部评审 P0/P1/P2 收口 → Web 工作台全面重做（零构建单文件）。
> 说明：D3（span 偏移）、D1（基线 ascender）、D9（压缩提示词注入）已于 §八 / §十二 落地；§十二 为外部评审缺陷修复的最终状态。

## 一、变更总览

| 编号 | 优化项 | 类型 | 默认状态 | 主要文件 |
| :---: | :--- | :--- | :--- | :--- |
| S1 | 回贴（Write-Back）链路逻辑梳理 | 文档 | — | `docs/WRITEBACK_LOGIC.md` |
| S2 | 回贴待办清单 D3/D1/D9 | 文档 | — | `docs/WRITEBACK_FIX_BACKLOG.md` |
| S3 | 全局字号一致性求解器设计 | 文档 | — | `docs/TYPE_SCALE_SOLVER.md` |
| S4 | **全局字号求解器实现（D10，吸收 D6）** | 功能 | **关闭**（`FIDELPDF_LAYOUT_ENGINE=legacy`） | `src/fidelpdf/layout/*`、`pass7`、`pipeline`、`qa_gate` |
| S5 | **Q1 CJK 断行禁则** | 功能 | 开启 | `pass7_typesetter.py` |
| S6 | **Q2 术语表强制校验** | 功能 | 开启 | `pass6_translator.py`、`errors.py` |
| S7 | **Q3 上标/脚注标记保留** | 功能 | 开启 | `pass4_guard.py`、`pass7`、`pass9`、`ir/schema.py` |
| S8 | 新增测试 | 测试 | — | `tests/test_type_scale_solver.py`（13）、`tests/test_translation_quality_fixes.py`（9） |
| S9 | 文档与变更记录同步 | 文档 | — | `CHANGELOG`、`DESIGN_SPEC`、`DEPLOYMENT`、`TESTING_GUIDE`、`README`、`TRANSLATION_QUALITY_ROADMAP` |
| S10 | **D1 基线真实 ascender + D3 span 显式偏移 + D9 压缩两轮闭环** | 功能 | 开启 | `fonts/embedder.py`、`pass9_writer.py`、`pass6_translator.py`、`pipeline.py`、`ir/schema.py` |
| S11 | **Web 工作台全面重做（零构建单文件，移除首屏上传框）** | 前端 | 开启 | `server/static/index.html` |
| S12 | **外部评审 P0/P1/P2 缺陷修复** | 功能/前端 | 开启 | `pass4_guard`、`pass6`、`pass7`、`pass9`、`layout/*`、`pipeline`、`qa_gate`、`config` |

---

## 二、S4 全局字号一致性求解器（最大变更）

### 问题

- 同一页正文 12/10/8pt 混排；同一张表六种字号；序号列被压到 4.96pt；同一级标题跨页大小不同。
- 根因：Pass 7 是「逐块贪心 + 粗粒度阶梯（0.95/0.92/0.88…）+ 表格行取中位数」，块与块之间无全局约束；自动扩框后每块都「刚好放得下」，缺少统一测量基准。

### 方案（Measure → Solve → Commit → Verify）

| 阶段 | 做法 |
| :--- | :--- |
| Measure | 每块 12 步二分求最大可行缩放 `m_b`（精度 1e-3），复用 `_wrap_and_measure` 的 HarfBuzz 真宽；测量基准为新增 `BlockIR.intent_bbox`（首次排版前捕获，自动扩框不污染） |
| Groups | 按「源字号聚类名次 × 角色」分组；表格数字列 `passthrough`（scale=1.0）、单列离群（表内同 rank < 2 且与列众数差 > 15%）提升到主体 rank、`preserve|unify` 策略 |
| Solve | 组 scale = 组内 `m_b` 的 q 分位（默认 0.9）+ **PAVA 保序**保证「源字号大 → 缩放不小于小字号」；低于组 scale 的块标 `escape` 并保留自身可行字号，绝不溢出 |
| Commit | 按解出的 scale 重排写回 `TypesetResult`；`pass9_writer.py` 未改动 |
| Verify | QA 新增 `scale_groups` / `group_scale_variance` / `escape_compress_blocks` / `escape_overflow_blocks` |

### 新增/修改

- 新增包 `src/fidelpdf/layout/`：`types.py` / `measure.py` / `groups.py` / `solve.py` / `engine.py` / `__init__.py`；
- `ir/schema.py`：`TypesetResult.group_id / target_scale / escape`、`BlockIR.intent_bbox`（全部可选，向后兼容）；
- `config.py`：`LayoutConfig` + 7 个环境变量（引擎、同步范围、可读下限比例/点数、分位、表格策略）；
- `pass7_typesetter.py`：`typeset_page_with_layout()`、`run_pass7_typeset(engine=...)`、`intent_bbox` 捕获；
- `pipeline.py`：预览/编辑/压缩统一走新入口；压缩候选改读 `escape`；
- `qa_gate.py`：4 项新指标；
- `errors.py`：`WARN_FONT_SCALE_ESCAPE`。

### 风险与取舍

- 组 scale 会让「本来放得下」的块跟着缩小（一致性成本）→ 用 q=0.9 把影响压到少数块；
- 默认关闭，需真实样本 A/B 后再切 `global`；
- 逃逸块保留自身字号并标记，不产生溢出；压缩执行仍由 pipeline 现有循环承担。

---

## 三、S5 Q1 CJK 断行禁则

- **问题**：CJK 逐字断行，标点可落行首（`，。、）`），开括号可留行尾（`（「`）。
- **方案**：断行后把行首禁则字符回挂到上一行（悬挂标点）、行尾开括号下推到下一行；仅移动过时重算行宽；拉丁文本零影响；`_wrap_and_measure` 与 `_wrap_spans` 双路径接入。
- **风险**：悬挂标点可能让行宽略超框，由 `_fits_box` 的 1.02 容差与后续缩字阶梯兜底；移动量上限 6 个 token，避免长距离回退。

## 四、S6 Q2 术语表强制校验

- **问题**：glossary 只注入 prompt，模型可无视。
- **方案**：`validate_translation_detail(..., glossary=...)` 校验「源块命中术语 → 译文必须包含对应译词」；失败时带术语提示重试；两次仍缺失则软接受并打 `WARN_TERM_MISS`（不回退源语言）；单字母拉丁术语跳过避免误报。
- **风险**：子串匹配对多义词可能偏严；软接受保证不会把源语言塞回目标文档。

## 五、S7 Q3 上标/脚注标记保留

- **问题**：上标带被合并进父行，字号与基线提升信息丢失，`x²`、`[1]` 变成行内普通数字（仅处理上标 rise > 0；下标不在本项范围）。
- **方案**：Pass 4 按「字号 ≤ 主字号 88% 且基线上移 ≥ 15% 主字号」识别短上标 run，用字符位置映射替换为 `{{KEEP_n}}`（`ProtectedToken(kind="superscript", size_ratio, rise_ratio)`）；Pass 7 原子测宽；Pass 9 按 `size_ratio` 缩字、按 `rise_ratio` 上移基线写回。
- **风险**：阈值基于经验（0.88 / 0.15），对极小字号或紧行距文档需回归样本；上标 run 长度上限 24 字符，超出不处理。

---

## 六、测试与回归

| 项目 | 结果 |
| :--- | :--- |
| 既有 110 例 | 全部通过（仅 1 例 monkeypatch 目标由 `typeset_page` 改为 `typeset_page_with_layout`，属调用链适配） |
| 新增 `test_type_scale_solver.py` | 13 例：rank 聚类、分位、PAVA、表格三策略、可读下限、幂等、引擎开关、逃逸自愈、文档级一致 |
| 新增 `test_translation_quality_fixes.py` | 9 例：禁则行首/行尾、拉丁零回归、术语 4 态、上标识别、原子透传、缩放测宽 |
| 全量 | **156 passed** |

## 七、文档

- 新增：`WRITEBACK_LOGIC.md`、`WRITEBACK_FIX_BACKLOG.md`、`TYPE_SCALE_SOLVER.md`、`TRANSLATION_QUALITY_ROADMAP.md`；
- 更新：`CHANGELOG_OPTIMIZATIONS.md`（§十二、§十三）、`DESIGN_SPEC.md`（Pass 4/6/7）、`DEPLOYMENT.md`（环境变量）、`TESTING_GUIDE.md`（124 函数 / 132 用例）、`README.md`。

## 八、S10 D1 / D3 / D9 收口（2026-12-14 追加）

| 项 | 实现 | 测试 |
| :--- | :--- | :--- |
| **D3** | `pass9_writer._align_token_offsets` + `_locate_token`：跳过连续空白、逐字符匹配，一次性算出每个 token 的字符偏移；`{{KEEP_n}}` 走精确 `find`；`_split_by_style` 改用显式偏移 | 重复行、空白折叠、span 切段 3 例 |
| **D1** | `EmbeddedFontHandle.ascent_em / descent_em`（子集 `hhea` 真值）；Pass 9 三个 valign 分支 + 竖排分支改用 `fs * ascent_em`，缺失回退 0.85 | ascender 暴露、基线位置 2 例 |
| **D9** | `shorten_text_with_llm` 新增 `box_w / box_h / font_size / glossary`；prompt 注入框尺寸 + 术语表 + 「不得增删事实/专名」；pipeline「压缩 → 复测 → 收紧 15% 再压」两轮闭环；`BlockIR.dst_text_origin / llm_compressed` 支持回滚 | prompt 内容、术语违规拒绝、字段往返 3 例 |
| **全局开关** | `FIDELPDF_LAYOUT_ENGINE=global` 已全链路生效（`translate_pdf` → IR `group_id` → 成品 PDF），默认仍为 `legacy` | 端到端 1 例 |

## 九、S11 Web 工作台重做（零构建单文件）

- **移除首屏上传卡片**：工作区默认呈现左右双栏空态（原稿视图 / 译文活画布占位），仅整窗拖拽时浮出导入层 `#dropzone.dragover`；`#pdfFile` 保留在顶栏文件胶囊中。
- **零构建单文件**：设计系统全部手写内联在 `static/index.html` 的 `<style>` 中，无 Node/npm/Tailwind CLI、无 CDN 运行依赖，离线可用；改界面即改即生效。
- **顶栏重做**：品牌 + 文件胶囊 + 语言/预设/页码 + 主操作 + 缩放段控件 + 渲染开关 + 预警/历史/术语/导出，四组用 `.tb-sep` 分隔，2px 渐变进度条 + 呼吸状态灯。
- **设计系统统一**：深空点阵背景、玻璃拟态抽屉、细滚动条、圆角控件、焦点环、悬浮/选中/锁定/告警四态；`<1100px` 单列，核心控件常显、顶栏可换行（不再隐藏目标语言/解析/缩放/框线）。
- **兼容性**：全部既有 DOM id / JS 契约（PDF.js 矢量渲染与 PNG 回退、spans 预览、历史抽屉与 localStorage 恢复、术语表、inspector 微调）保持不变。
- **回归**：161 例全通过（含 3 个 HTML 契约用例）。

## 十、未做（供评审判断范围）

| 编号 | 事项 | 状态 |
| :--- | :--- | :--- |
| — | 默认切 `FIDELPDF_LAYOUT_ENGINE=global` | 待真实样本 A/B |
| — | 压缩前后对比/回滚的 Web UI | 数据结构已就绪（`dst_text_origin` / `llm_compressed`），UI 未接 |

> 后续工程演进按 [PRD_GAP_AND_ROADMAP.md §五（E1–E4）](./PRD_GAP_AND_ROADMAP.md#五工程演进近期优先计划解决长尾-pdf-质量与可维护性) 推进（真实语料 A/B 门禁 → Pass 7 瘦身收敛 → 工作台闭环与 QA 自愈 → 断点续跑与场景聚焦）。

## 十一、建议评审关注点

1. 组 scale 用「分位 + 逃逸」而非「全组取最小」，是否接受少数块字号不一致；
2. 表格意图判定（数字列 passthrough / 单列离群提升 / unify）是否有漏判场景；
3. 禁则悬挂标点允许行宽略超，是否应改为强制缩字；
4. 术语校验用子串匹配 + 软告警，是否足够；
5. 上标检测阈值（0.88 / 0.15）与 24 字符上限是否合理；
6. `intent_bbox` 的设计是否会与用户手动拖拽/增量编辑产生冲突。

## 十二、S12 外部评审 P0/P1/P2 缺陷修复

| 优先级 | 缺陷 | 修复 |
| :--- | :--- | :--- |
| P0 | Q3 上标用全段基线中位数，多行段落上半部分被误判；rise 相对段落中线导致飞天；旋转块未抬升 | `_superscript_runs` 改为**按行聚类**，相对同行基线与主体字号判定，rise 夹在 `0.15~0.70`；Pass 9 旋转块按 `(sin_r, -cos_r)` 抬升 |
| P0 | `_char_positions` 查找失败回退到 0，错替前文相同字符 | 只做前向匹配，失败即跳过 |
| P0 | S4 测 `intent_bbox` 却用扩框后的 `layout_bbox` 提交；表格单元格丢失行高 | 提交复用测量盒；表格单元格高度取「intent 与整行高度」较大者 |
| P0 | PAVA 同 rank 跨 role 互相截断，且下压击穿 floor | 按 rank 取最小值 + 同 rank 角色等量平移（保留差异），floor 最后硬生效 |
| P0 | D9 用自身已缩小字号复测，一轮即误判；改写后 span 偏移失效 | 新增 `TypesetResult.group_scale`，按组目标字号复测；改写时清空 `dst_start/dst_end` |
| P2 | 行宽测量用 `len(tok)` 而非显式 offset；软断词 `-` 漂移；`_wrap_spans` 重测 start=0；禁则空行 / ASCII `%` / 重复 `（` | 全部修复，禁则集合清理 |
| P2 | 术语校验未覆盖缓存/重译/flow；软接受写缓存；ASCII 子串误报 | 全链路传 glossary；软接受不写缓存；拉丁术语词边界匹配 |
| P2 | 死配置、无界缓存、组方差统计错对象、预览/导出不一致 | 删除死参数；缓存加锁 + 4096 上界 + 补键；方差改 `target_scale`；`sync=doc` 的预览差异写入文档 |
| P2 | Tailwind 投入产出倒挂、Windows-only 构建、窄屏隐藏核心控件 | **移除 Tailwind/Node 工程，前端保持零构建单文件**；核心控件常显、顶栏可换行 |
| P2 | 清单与工作区不同步、`.run/` 与 CRLF 污染 | 更新本文档；新增 `.gitattributes`（LF 归一）、`.gitignore` 加 `.run/` |

**第二轮复审（新引入回归）**

| 优先级 | 缺陷 | 修复 |
| :--- | :--- | :--- |
| P0 | 禁则 `while len(nxt) > 1` 让「末行只剩一个句号」永不回挂 | 恢复 `while nxt`，空行由既有清理逻辑删除 |
| P0 | 重译页 / 跨页 flow 未接 `soft_term_ok`，漏术语直接回退源语言 | 两条路径补软接受 + `WARN_TERM_MISS` |
| P0 | `_enforce_hierarchy` 退化为 min 单向截断（漏约束 + 单点连坐） | 改回**按 role 的加权 PAVA**，floor 最后硬生效 |
| P0 | 合并单元格多段落同时独占整格高度 | 仅当格内只有 1 个块时才放宽到 `cell_h` |
| P0 | 软断词 `-` 使下一 token 偏移 1 位 | `_locate_token` 返回 `(start, end)`，按真实结束位置推进 |
| P0 | D9 `max_chars` 用缩小字号、`_fits_now` 用扩框盒 | 改用组目标字号与 `intent_bbox` |
| P2 | 缓存键只含 token 名；上标行聚类按前一字符链式漂移；术语哈希用裸子串；文档残留 | 缓存键含 token 负载；按行首锚点聚类；统一 `_contains_term`；修正环境变量数/用例数/窄屏分隔线 |

> **说明**：工作区中 `pass3_layout.py`（+90 行）与 `pass6` 的 echo 检测属于**本次会话之前**的未提交改动，不在本次交付清单内；本次仅在其之上做 S12 修复。
> **回归**：新增 `tests/test_review_fixes.py` 16 例，全量 **161 例通过**。
