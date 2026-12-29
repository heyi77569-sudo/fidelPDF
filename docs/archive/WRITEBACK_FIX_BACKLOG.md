# 回贴链路待修清单（Write-Back Fix Backlog）

> 来源：[WRITEBACK_LOGIC.md](./WRITEBACK_LOGIC.md) 第 9 节。本轮先录入 **D3、D1** 两项（肉眼可见错位，建议优先修）；D2 / D4~D8 待排期后再追加。

## 进度总览

- [x] **D3** — spans 行首定位改用显式字符 offset（不再用 `find` 猜）— ✅ 2026-12-14
- [x] **D1** — 基线锚定改用字体真实 ascender（不再写死 `0.85 * fs`）— ✅ 2026-12-14
- [x] **D9** — 大模型压缩兜底（可读性下限 0.85/9pt + 两轮闭环 + 可回滚）— ✅ 2026-12-14
- [x] **D10** — 全局字号一致性求解（已落地，默认关闭；吸收 D6）
- [x] **D11** — 窄表格中译英水平穿格溢出、词内硬拆（`Gr/ade`）与无空格造词（`GenCompCrse`）— ✅ 2026-12-20 已落地（自适应 padding + 真窄体 + 防造词 prompt + `Tz`/Web `scaleX` 同步）

---

## D3：spans 行首定位漂移，导致粗体/颜色串行 — ✅ 已实现 2026-12-14

**现象**：局部加粗、斜体、改色的文字，实际画出来会「串位」——该粗的没粗、粗到了隔壁词，或颜色串到下一行。

**根因**（[pass9_writer.py](../src/fidelpdf/passes/pass9_writer.py) `_build_page_overlay_bytes`）：

- 定位一行在 `dst_text` 里的起始偏移，靠的是一句启发式：

```python
joined = "".join(line_toks)
probe = joined.strip()
found = (blk.dst_text or "").find(probe, dst_cursor)
if found >= 0:
    line_start_off = found
```

- 但换行时 token 被 `rstrip()`、连续空白被 `_tokenize_for_wrap` 折成单个 `" "`，所以 `sum(len(token))` 早已不等于 `dst_text` 中的真实偏移；
- `find(probe, dst_cursor)` 只是兜底，**遇到重复行/重复短词**（`Total`、`合计`、`Name` 这类）会命中更早的相同片段，偏移直接跑偏；
- 后续 `_split_by_style` 按这个偏移切段，于是样式切到错误字符上。

**修复方案**（推荐 A）：

- **A. 换行时就把 offset 记下来**：新增 `TypesetResult.line_token_offsets: list[list[int]]`（与 `line_tokens` 等长，每个 token 一个 `start` 偏移）。`_tokenize_for_wrap` 补 offset，`_wrap_spans` 已有 `_iter_atoms_with_offsets` 可直接复用。Writer 优先用 offset，缺失时回退旧 `find` 逻辑（兼容旧 IR / 旧 `ir_{lang}.json`）。
- B. 把 offset 编码进 token 字符串（脏、易污染文本，**不推荐**）。

**验收标准**：

1. 新增单测：`dst_text = "Total: 10\nTotal: 20"`，仅第二行带 span → 断言只有第二行渲染粗体；
2. 新增单测：译文含连续双空格 / 换行 → `_split_by_style` 切出的每段都是 `dst_text` 的真实子串；
3. [test_layout_guard_translate.py](../tests/test_layout_guard_translate.py) 现有 spans 用例全绿；
4. `fidelpdf qa` 的 `rendered_collisions` / `width_oob` 不回归。

**影响面**：IR Schema 新增可选字段（向后兼容）、`serialize_page_for_ui`（前端）、`pass7` 三处构造 `TypesetResult` 的位置、磁盘 IR 反序列化。

**风险**：改动面横跨 pass6/pass7/pass9/前端，需要一次性把所有 `TypesetResult(...)` 构造点补齐默认值；旧工作区文件必须能正常回退。

**工作量**：约 0.5~1 天（含测试）。

---

## D1：基线写死 `0.85 * fs`，跨字体上下漂移 — ✅ 已实现 2026-12-14

**现象**：译文整体比原字高一点或低一点（1~2pt），细看能发现基线不齐，尤其 CJK 与拉丁混排、serif 与 sans 混排时。

**根因**（[pass9_writer.py](../src/fidelpdf/passes/pass9_writer.py) `_build_page_overlay_bytes`）：

```text
valign=top    : y0 = ly0 + 0.85 * fs
valign=middle : y0 = ly0 + (box_h - total_h)/2 + 0.85 * fs
valign=bottom : y0 = ly1 - total_h + 0.85 * fs
竖排分支       : cur_vy = ly0 + row_idx * fs * 1.05 + 0.85 * fs
```

`0.85` 是「基线到字面顶」的**经验值**。实际 ascent 来自字体 `hhea`/`OS/2`/CFF：CJK 字体常为 `1.0~1.16em`，拉丁约 `0.9em`，固定 0.85 必然系统性偏移。

**修复方案**：

1. [embedder.py](../src/fidelpdf/fonts/embedder.py) 的 `EmbeddedFontHandle` 暴露 `ascent_em`（子集字体的 `ascent / 1000`）与 `descent_em`；
2. Writer 用 `handle.ascent_em * fs` 替代 `0.85 * fs`（三个 valign 分支 + 竖排分支）；
3. handle 缺失时回退 0.85；
4. **先确认 Pass 3 的 `layout_bbox` 口径**——如果是「行盒」而非「字面框」，更稳的锚定是
   `ly0 + (fs*lh - fs*(ascent+descent))/2 + ascent*fs`（半行距 + 上留白）。这一条决定改法，开工前先拍板。

**验收标准**：

1. 单测：同一段落分别用 serif / sans 两套 spec，断言用 `ascent_em` 算出的基线差 < 0.2pt；
2. 视觉回归：[test_golden_benchmark.py](../tests/test_golden_benchmark.py) 渲染基准不回归（或手动渲染 3 个真实样本对比）；
3. 竖排用例不回归。

**风险**：`ascent` 必须取**子集后**的 `hhea`（与真正嵌入的字体一致），不能取原字体；当前 `subset_and_embed_font` 里的 `ascent` 变量已是子集值，直接透出即可。

**工作量**：约 0.5 天（依赖 D3 的测试基建做视觉回归）。

---

## D9：大模型压缩兜底（可读性下限上移 + 两轮闭环）— ✅ 已实现 2026-12-14

**目标**：把「缩到 6pt 还溢出」的结局，改成「先保可读字号 → 让 LLM 压缩 → 压完复测 → 最多两轮 → 仍不行才允许溢出告警」。**宁可告警，不缩蚂蚁字，不丢内容。**

**已定策略**（2026-12-14 拍板）：

| 编号 | 决策 | 取值 |
| :---: | :--- | :--- |
| ① | 可读性下限 | `min_fs = max(orig_fs × 0.85, 9.0pt)`（原 `0.65 / 6pt`） |
| ② | 自动压缩时机 | 只在**翻译阶段**（Pass 6 之后）跑一次；渲染/导出不再静默改译文 |
| ③ | 手动入口 | 新增「一键压缩本页溢出块」，复用同一套压缩逻辑 |
| ④ | 可逆性 | 保留 `dst_text_origin`，UI 可对比、可回滚 |

**新阶梯（与现状对比）**：

| 档位 | 现状 | 新策略 |
| :--- | :--- | :--- |
| 借宽 / 借高 / 下推 | 保留 | 保留 |
| 压行距 / 字距 | 1.18 → 1.05、-0.03em | 保留 |
| 缩字号 | 0.95 → **0.65 或 6pt** | 0.95 → **0.85 或 9pt**，撞下限即停 |
| LLM 压缩 | 一轮、只给字数 | **两轮闭环**：压 → `_fits_box` 复测 → 放不进就 `max_chars × 0.85` 再压 |
| 最终兜底 | 4pt + `WARN_OVERFLOW` | 保留可读字号 + `WARN_OVERFLOW`（**不再缩**） |

**自动触发条件**：

- 块级：`typeset_result.warning == WARN_OVERFLOW` 且 `fitted_font_size <= min_fs + 0.05`（已撞可读下限）；
- 长度：中文 ≥ 8 字、纯拉丁 ≥ 18 字（沿用现状，避免无意义请求）；
- 排序：全文按「需要高度 / 框高」降序取前 **20 块**；每块最多 **2 轮**；单块超时沿用 `FIDELPDF_LLM_TIMEOUT`；
- 排除：`user_edited`、`locked`、纯数字/编号块。

**压缩硬约束（写进 prompt）**：

1. 数字、单位、`{{KEEP_n}}` 原样保留；
2. 术语表命中的词不许换同义词；
3. 只删修饰语，不删事实、条款、专名；
4. 目标语言不变，不新增任何解释；
5. 输出必须短于当前译文，否则丢弃。

**数据结构（IR schema 1.3 增量，全部可选、向后兼容）**：

```python
class BlockIR:
    dst_text_origin: Optional[str] = None   # 压缩前的译文，用于回滚
    llm_compressed: bool = False            # 是否被 LLM 压缩过
    compression_rounds: int = 0             # 实际轮次（0 / 1 / 2）
```

**现状根因（为什么必须改、别改错地方）**：

- 缩句 prompt 只拼了 `max_chars` 一个约束，**没有容器尺寸、没有术语表、没有语义护栏**（[pass6_translator.py:793](../src/fidelpdf/passes/pass6_translator.py#L793)）；
- **Pass 7 的 Stage 5 是死代码**：`typeset_page` 从来没传过 `shorten_cb`，真正干活的只有 [pipeline.py:429](../src/fidelpdf/pipeline.py#L429) 那轮独立循环——D9 的落点认准后者。

---

## D9 实施拆解

| 步骤 | 落点 | 改什么 | 预估 |
| :--- | :--- | :--- | :--- |
| S1 可读性下限 | [pass7_typesetter.py](../src/fidelpdf/passes/pass7_typesetter.py) `_fit_single_block` | `min_fs = max(orig_fs*0.85, 9.0)`；抽成 `config.py` 的 `FIDELPDF_READABLE_FLOOR_RATIO` / `FIDELPDF_READABLE_FLOOR_PT`；Stage 4c / Stage 6 的 `hard_floor`、表格行同步段的 `row_fs` 下限同步改；QA 的 `min_font_scale` 阈值同步 | 0.5 天 |
| S2 prompt 扩展 | [pass6_translator.py:793](../src/fidelpdf/passes/pass6_translator.py#L793) | 签名加 `box_w / box_h / font_size / glossary`；system 加框尺寸 + 5 条硬约束；复用 `_glossary_clause` | 0.5 天 |
| S3 两轮闭环 | [pipeline.py:429](../src/fidelpdf/pipeline.py#L429) | 一次性候选改为 round 循环：每轮压完 `_wrap_and_measure` + `_fits_box` 复测，放不进则 `max_chars = int(len(text) * 0.85)` 再压，2 轮停 | 1 天 |
| S4 可逆与标记 | [schema.py](../src/fidelpdf/ir/schema.py) + `serialize_page_for_ui` + [index.html](../src/fidelpdf/server/static/index.html) | 写 `dst_text_origin` / `llm_compressed` / `compression_rounds`；UI 加「已压缩」徽标、原文/压缩对比、「恢复原译」 | 1 天 |
| S5 手动入口 | [app.py](../src/fidelpdf/server/app.py) | `POST /api/v1/jobs/{job_id}/pages/{page_index}/compress`：只处理该页 `WARN_OVERFLOW` 块，复用 S2/S3，返回新 `ir_revision` | 0.5 天 |
| S6 清理死钩子 | `pass7_typesetter.py` | 删掉 `shorten_cb` 参数（生产无人传），统一由 pipeline 调度；同步改相关单测 | 0.2 天 |

**验收标准**：

1. 单测：12pt 正文撞到 10.2pt 仍溢出 → 触发压缩，不再继续缩字；
2. 单测：两轮压完仍放不进 → 保留原译 + 可读字号 + `WARN_OVERFLOW`，**断言一个字符都没少**；
3. 单测：`dst_text_origin` 回滚后 `typeset_result` 与压缩前完全一致；
4. 单测：mock provider 断言 prompt 含框尺寸、术语表、5 条硬约束；
5. 集成：真实样本（表格短标签、英译德长词）统计「压缩触发率 / 二次溢出率」；
6. QA：新增 `compressed_blocks`、`avg_compression_ratio` 两项指标，门禁不回归。

**风险与回滚**：

- 压缩**语义有损**：法律/合同类建议 `FIDELPDF_AUTO_COMPRESS=0` 关闭自动压缩，只留手动按钮；
- LLM 调用增加（≤20 块/文档），需盯 P95 耗时；
- 回滚路径：`dst_text_origin` 一键恢复；两个环境变量可整体关掉。

## D10（已落地）：全局字号一致性求解 —— 吸收 D6

**目标**：同一排版角色（正文 / 标题 / 表格 / 页眉）在整份文档内共享一个缩放比；表格行内不再出现多种字号，序号列不再被拖到 4.96pt。

**已交付**：

- 新增 `src/fidelpdf/layout/`（`measure → groups → solve → engine`），Pass 7 变为「逐块 fit + 全局归一」两阶段；
- `BlockIR.intent_bbox` 固定测量基准，`TypesetResult.group_id / target_scale / escape` 承载解；
- 表格意图：数字列 `passthrough`、单列离群提升、`preserve|unify` 开关；
- PAVA 保证「源字号大 → 缩放不小于小字号」，组内方差恒为 0；
- 逃逸标记与 pipeline 压缩循环打通（D9 的求解侧）；
- QA 新增 4 项指标；新增 13 例测试，全量 **123 例通过**。

**默认状态**：`FIDELPDF_LAYOUT_ENGINE=legacy`（关闭）。开启方式见 [TYPE_SCALE_SOLVER.md](./TYPE_SCALE_SOLVER.md) §12.3。

**实现状态（2026-12-14）**：D3 / D1 / D9 已全部落地，见下节「实现落点」。

**排期**：D3 → D1 → D9 已完成；剩余「切默认 `global` + 真实样本 A/B」1 天。

---

## 实现落点（D1 / D3 / D9）

| 项 | 实现 | 测试 |
| :--- | :--- | :--- |
| **D3** | `pass9_writer._align_token_offsets` + `_locate_token`：按「跳过连续空白、逐字符匹配」一次性对齐每行 token 的字符偏移，替换原 `dst_text.find(probe)` 启发式；`_split_by_style` 改用显式 offset | `test_writeback_fixes.py::test_token_offsets_*`、`test_span_style_uses_explicit_offsets_not_find` |
| **D1** | `EmbeddedFontHandle` 暴露 `ascent_em` / `descent_em`（取子集字体 `hhea`）；`pass9_writer` 三个 valign 分支与竖排分支改用 `fs * ascent_em`，缺失回退 0.85 | `test_embedded_handle_exposes_real_ascent`、`test_baseline_uses_handle_ascent` |
| **D9** | `shorten_text_with_llm` 新增 `box_w / box_h / font_size / glossary` 参数：prompt 注入「框尺寸 + 术语表 + 不得增删事实/专名」；`pipeline._shorten_one` 改为「压缩 → 复测 → 收紧字数再压」两轮闭环；`BlockIR` 新增 `dst_text_origin` / `llm_compressed` 支持回滚 | `test_shorten_prompt_includes_box_and_glossary`、`test_shorten_rejects_glossary_violation`、`test_compression_metadata_fields_round_trip` |


---

## D11：窄表格中译英水平穿格溢出、词内硬拆与同列译法不统一 — 📝 2026-12-19 待修

**实测样本**：`corpus/01_tables_reports/shandong_city_service_college_transcript_zh.pdf`（中译英成绩单）

**现象**：
1. **穿格压邻列**：`GenCompCrse` 越出「课程性质」列右界直接压住相邻成绩/学分 `2.0`；`Credits`、`Medium` 贴边甚至压框。
2. **词内硬劈**：表头 `Grade` 被直接拆成两行 `Gr / ade`，而不是优先微缩收进单行。
3. **造词与译法分裂**：同列枚举项出现 `Public Compulsory` / `Public Req` / `GenCompCrse` / `GenComp` / `Gen req` 等多种写法，且无空格驼峰词导致无法按空格换行。
4. **超宽短词未走缩句**：长度 `< 18` 字符的英文窄格译文被 `pipeline.py` 跳过 Tier-4 缩句。

**根因**：
1. [pass7_typesetter.py](../src/fidelpdf/passes/pass7_typesetter.py) 最小字号锁死在 `0.65 * orig_fs` 且 [pass9_writer.py](../src/fidelpdf/passes/pass9_writer.py) 无 PDF 水平缩放（`Tz`），导致单个超宽词在 `0.65x` 下仍大于列宽时直接画出格线；
2. 表格行高够两行时 `allow_break=True` 在 Stage 0 即允许词内硬切，优先级高于缩字/压窄；
3. [pipeline.py](../src/fidelpdf/pipeline.py#L445) 按字符数 `< 18` 过滤缩句候选，未按 `max_lw > box_w * 1.35` 判断横向严重超宽。

**待实施修复方案**：
1. **Pass 9 引入水平压窄 `Tz`（`70~98 Tz`）**：表格单元格行宽 `line_w > box_w` 时优先按 `max(70, box_w / line_w * 98)` 水平压窄，保字高与清晰度；
2. **Pass 7 表格不穿格兜底 & 优先级调整**：单英文词优先缩字 + `Tz` 单行容纳，其次按空格换行，最后才词内断行；若 `Tz=70%` 仍超宽，允许 `table_cell` 进一步按比例收紧字号至 `max_lw <= box_w`（下限 4.5pt），物理保证不越界；
3. **窄格字体优先 Condensed**：`table_cell` 目标为拉丁语系时优先选用窄体无衬线（`Noto Sans Condensed` / `Roboto Condensed`，OFL/Apache-2.0）；
4. **翻译与缩句联动**：窄单元格 prompt 禁止无空格粘连造词（使用带空格或标准简称），`pipeline.py` 放开「横向超宽 `max_lw > box_w * 1.35`」短块走缩写重试。
