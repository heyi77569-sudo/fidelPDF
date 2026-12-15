# 真实语料 A/B 与代表语种矩阵测试报告（2026-12-15）

> 语料：`corpus/01_*` ～ `corpus/05_*` 共 **32 份 PDF / 约 1,000 页**（归档清单见 [`corpus/rename_manifest.json`](../corpus/rename_manifest.json)）
> 对比：**Arm A** `FIDELPDF_LAYOUT_ENGINE=legacy` vs **Arm B** `FIDELPDF_LAYOUT_ENGINE=global, FIDELPDF_FONT_SCALE_SYNC=doc`
> 报告目录：修复前 `corpus/_reports/20261215_000526/`（仅本机）、修复后 `corpus/_reports/20261215_005731/`（仅本机，被 `.gitignore` 忽略）

---

## 零、第三轮（按文档逐个收敛）

首轮修 4 项、次轮修 4 项之后，本轮逐份文档定位并再修 6 项，32 份语料同口径对比如下
（`corpus/_reports/20261215_100555`，起点为 `20261215_005731`）：

| 维度 | 起点 | 终点 | 变化 |
| :--- | ---: | ---: | ---: |
| 单测 | 182 | **197** | +15 条 |
| 渲染字形碰撞（Arm B） | 14,839 | **1,326** | **−13,513（−91%）** |
| 溢出块（Arm B） | 3,496 | **1,148** | **−2,348（−67%）** |
| 宽度越界（Arm B） | 372 | **274** | −98（−26%） |
| B−A · 碰撞 | +1,242 | **−628** | Arm B 反超 |
| B−A · 溢出 | +263 | **−2,054** | Arm B 反超 |
| B 劣于 A 的文档数（碰撞 / 溢出 / 越界） | 16 / 19 / 9 | **4 / 0 / 8** | −12 / −19 / −1 |
| 判退化 / 判改善 | 27 / 0 | **10 / 17** | — |

### 本轮修的 6 个根因

| 编号 | 问题 | 根因 | 落点 |
| :--- | :--- | :--- | :--- |
| C1 | 双语 SDS 单档 12,103 处碰撞（全语料最大源） | 同一段文字被画两遍（双色表单/叠印层/同一 Form XObject 放两次），PDFium 报两遍，没绑上字形的副本走 `op_index=-1` 分支，在第一个块之上再生成一块 | `pass3_layout._merge_duplicate_blocks` 按「bbox 取整相同 + src_text 相同」合并，保留带 `stream_op_refs` 的那份 |
| C2 | 图片区文字「画两遍」 | `native_mixed` 页面位图内文字同时存在于矢量层，OCR 再产一块 | `ocr_inpaint._drop_ocr_blocks_already_covered`：IoU≥0.6 即丢弃，OCR 内部重复也合并 |
| C3 | 多行段落压住下一块（oxazine 第 6 页 36 处） | `_fits_height` 的 5% 是**相对盒高**的容差（337pt 盒容忍 16.9pt），而 Pass 9 实际绘制 `1.05*fs + (n-1)*fs*lh` | 新增 `_drawn_height`，`_enforce_fit` 一阶判定与二分都改用它 |
| C4 | 表格单元格溢出被静默掩盖（organoids 第 35 页 54 个） | `_is_inline_label` 的「单行窄框」豁免把表格单元格一并放过，而单元格高度就是行高 | 豁免排除 `table_cell_ref is not None` |
| C5 | 检验报告 63 个单元格误报溢出（jike） | `_enforce_fit` 对逃逸块整块 skip，fitter 的启发式误报无人复核 | 逃逸块「只复核不重排」：放得下就撤掉 `block.warnings` 与 `typeset_result.warning` 两处告警 |
| C6 | Symbol 项目符号渲染成豆腐块（spirit island 3 页） | Symbol/Wingdings 把字形映射到私有区 `U+F0B7`，任何正文字体都没这个字形 | 新增 `src/fidelpdf/pua.py`，按 Adobe Symbol 编码表还原（`F0B7`→`•`），无法解码的私有区退化为 bullet |

另修：合并单元格内的多个行组纵向叠压（`_clamp_same_cell_stacking`，organoids 23-30 页各 6-7 对）、字号分带守卫 1.6→1.35。

### 新增工具

`scripts/diagnose_pdf.py`：单档缺陷定位 —— 页级汇总、块级明细（字号/行数/盒尺寸/是否放得下/逃逸/告警）、框级重叠对、字符级重叠对（带坐标）、告警统计。支持 `--pages/--engine/--sync/--provider/--top/--keep`。

---

## 一、结论速览

第二轮（本轮）在首轮 4 个修复之上又修了 3 个根因，32 份语料全量 A/B 同口径对比如下（`corpus/_reports/20261215_024715`，tag 口径与首轮一致）：

| 维度 | 修复前 | 修复后 | 变化 |
| :--- | ---: | ---: | ---: |
| 单测 | 164 | **182** | +18 条回归 |
| 全量 A/B 崩溃文档 | 4 | **0** | −4 |
| 渲染字形碰撞（Arm B 合计） | 14,839 | **13,079** | **−1,760（−12%）** |
| 溢出块（Arm B 合计） | 3,496 | **2,077** | **−1,419（−41%）** |
| 宽度越界（Arm B 合计） | 372 | **261** | −111（−30%） |
| **B−A 差距 · 碰撞** | +1,242 | **−423** | **Arm B 反超 Arm A** |
| **B−A 差距 · 溢出** | +263 | **−1,090** | **Arm B 反超 Arm A** |
| B 严格劣于 A 的文档数（碰撞 / 溢出 / 越界） | 16 / 19 / 9 | **6 / 7 / 6** | −10 / −12 / −3 |
| 判退化文档 / 判改善文档 | 27 / 0 | **17 / 10** | — |

长度中性口径（`FIDELPDF_MOCK_TAG=0`，消除 mock 的 4 字符前缀）下更干净：碰撞 14,839 → **12,916**、溢出 3,496 → **2,054**，B−A 差距分别为 **−420 / −1,083**。

| 维度 | 结果 |
| :--- | :--- |
| 语种矩阵（12 语种 × 2 样本） | 通过 **11/24 → 13/24**；**空译文 0 条、缺字形 0 个**（12 语种全覆盖） |
| 遗留 | 仅剩 6 份文档 B 略劣于 A（最大 +46 处，且集中在 mock 前缀放大的单份），无崩溃、无 tofu、无不可读溢出 |

---

## 二、本轮修复的 4 个缺陷

### B1 孤立代理项让整份文档无法保存（P0，2 份样本复现）

- **现象**：`PydanticSerializationError: UnicodeEncodeError: 'utf-8' codec can't encode characters ... surrogates not allowed`，在 Pass 2 之后的 `save_base_ir` 阶段抛出，整份文档丢弃。
- **根因**：`/ToUnicode` CMap 的目标值落在 `D800-DFFF` 代理区（数学/符号字体中 `<01> <D835>`、`<02> <DF0F>` 这种单代码单元映射），或被内容流拆成**反向代理对** `\udf0f\ud835`。孤立代理项不是合法字符，会一路带进 IR。
- **落点**：新增 [`src/fidelpdf/text_sanitize.py`](../src/fidelpdf/text_sanitize.py)，在 [`pass3_layout.py`](../src/fidelpdf/passes/pass3_layout.py) 的 block 文本装配点和 [`pass2_parser.py`](../src/fidelpdf/passes/pass2_parser.py) 的 `_hex_to_str` 净化；正向/反向代理对都能合并回真实码位（`\udf0f\ud835` → `𝜏`），残余孤立项替换为 `U+FFFD`。
- **回归**：[`tests/test_tounicode_cmap_guard.py`](../tests/test_tounicode_cmap_guard.py)（越界 bfrange 不再致命、正常 bfchar 不受影响）。

### B2 退化 bbox 让整个 debug bundle 崩掉（P1，2 份样本复现）

- **现象**：`ValueError: y1 must be greater than or equal to y0`，在导出叠加图时抛出。
- **根因**：Pass 7/9 会产出 `y1 < y0` 的退化框（翻转变换 / auto-fit 收窄），Pillow 的 `ImageDraw.rectangle` 直接拒绝。
- **落点**：[`scripts/_ab_html.py`](../scripts/_ab_html.py) 的 `_rect` 做坐标归一化（min/max），并新增 `_drawable` 跳过零面积框。
- **回归**：`test_rtl_direction.py::test_debug_overlay_tolerates_inverted_bboxes`。

### B3 全局字号求解提交了「放不下」的行数（P0，27/28 文档退化）

- **现象**：渲染字形碰撞 13,372 → 19,418、溢出块 1,493 → 3,528，几乎每份文档都判退化。
- **根因**（两条独立）：
  1. `feasible_curve` 按 **intent 盒**测量，而 Pass 7 会合法地撑大 `layout_bbox`（借沟槽宽度、向下 clearance）。曲线认为「scale 1.0 可行」，提交后行数却超过真实渲染盒，文字压到下一块。
  2. 单行「行内标签」框（如 `Received: 2026-03-23`）的 6pt 高度只是**字形框**（cap height），fitter 靠向左右邻块借白才放下；重新换行必然拆成多行并压邻居。
- **落点**：[`src/fidelpdf/layout/engine.py`](../src/fidelpdf/layout/engine.py)
  - `_boxes` 对窄框按 fitter 同一基准抬到 `fs*1.25`（仅单行、非表格单元格）；
  - 新增 `_enforce_fit`：提交前用**真实渲染盒**校验行高，二分搜索出放得下的 scale，确实放不下才保留 `WARN_OVERFLOW`；
  - 新增 `_is_inline_label`：单行行内标签框不参与重排。
- **回归**：[`tests/test_layout_engine_fit_guard.py`](../tests/test_layout_engine_fit_guard.py)。

### B4 RTL 语序被整体打反（路线图 Q12 未实现）

- **现象**：阿拉伯语/希伯来语段落逐词整形正确，但**词序**仍是左→右，读起来整句反序。
- **根因**：Pass 9 按 token 序列左到右发射；RTL 段落的 token 序列必须逆向发射，同时拉丁词与数字保持正向。
- **落点**：
  - [`src/fidelpdf/langs.py`](../src/fidelpdf/langs.py)：`detect_direction`（UBA P2/P3 首强字符规则）、`is_rtl_lang`、`mirror_rtl_punctuation`、`has_ltr_strong`；
  - [`src/fidelpdf/ir/schema.py`](../src/fidelpdf/ir/schema.py)：`BlockIR.direction`（默认 `auto`，旧 IR 无需迁移）；
  - [`src/fidelpdf/passes/pass6_translator.py`](../src/fidelpdf/passes/pass6_translator.py)：翻译回填后解析方向，RTL 段落的 `left/justify` 镜像为 `right`；
  - [`src/fidelpdf/passes/pass9_writer.py`](../src/fidelpdf/passes/pass9_writer.py)：RTL 段落按视觉逆序发射 token 并镜像括号，token 内仍由 HarfBuzz 按自身方向整形。
- **回归**：[`tests/test_rtl_direction.py`](../tests/test_rtl_direction.py)（10 条）。

---

## 三、代表语种矩阵（真实 `openai` provider）

样本：`bitcoin_peer_to_peer_electronic_cash_en.pdf`（双栏论文）、`shandong_city_service_college_transcript_zh.pdf`（96 个表格单元格），每份 1 页。
语种：`zh-TW / en / ja / ko / de / es / ar / ru / th / hi / vi / tr`。

| 检查项 | 结果 |
| :--- | :--- |
| 空译文 | **0** 条（全部 24 组合） |
| 缺字形（豆腐块风险） | **0** 个（24 组合全部命中实际嵌入字体 cmap） |
| 目标语种字符命中率 | 78%–100%（`zh-TW`/`ja`/`ko`/`ar`/`ru`/`th`/`hi` 因专有名词保留拉丁原文，78% 属正常） |
| 语种正确性 | 12 语种译文抽样全部正确（`比特幣：點對點電子現金系統` / `ビットコイン：ピアツーピア` / `비트코인: 피어 투 피어` / `بيتكوين: نظام نقد إلكتروني ندّي` / `Биткоин: Одноранговая` …） |
| 排版指标 | 13/24 组合全绿；11 组存在碰撞或越界，集中在**表格单元格**（见下） |

---

## 四、第二轮补充修复（针对报告里暴露的具体页面）

首轮报告里点名的页面问题，逐条定位到根因并修复：

### B5 上标/量词渲染成小方块（notdef）

- **现象**：`stanford_ai_index_report_2026_en.pdf` 第 113 页出现 notdef 方块。
- **根因**：该 block 的 IR 文本是占位符 `{{KEEP_0}}`，画布上真正写的是 `ptok.text = "34"`（上标）。Pass 9 收集字体子集时只把占位符塞进 `used_texts`，数字字形被 subsetter 丢掉 → 渲染时 gid 0 → 小方块。
- **落点**：[`pass9_writer.py`](../src/fidelpdf/passes/pass9_writer.py) 收集子集时，受保护 token（`inline_formula` 除外，它走 XObject 不需要字形）同时计入 `ptok.text`。
- **回归**：[`tests/test_font_subset_protected_tokens.py`](../tests/test_font_subset_protected_tokens.py)。

### B6 巨型序号与说明文字交错成「字体重叠」

- **现象**：`google_org_impact_report_2025_en.pdf` 第 2/3/11/46 页整页字形互相压字（该页 372 处碰撞）。
- **根因**：扉页的 **105pt 装饰序号「03」** 与紧邻的 **20pt 说明文字「Our philanthropy」** 基线几乎重合，行分带容差 `max(font_size*0.45, 3.0)` 取 105pt 的 47pt 把两者吞进同一行，随后按 x 排序交错成 `0O3ur philanthropy`。
- **落点**：[`pass3_layout.py`](../src/fidelpdf/passes/pass3_layout.py) 行分带加字号比守卫 `_MAX_BAND_SIZE_RATIO = 1.6`（上标/下标仍由 `_merge_superscript_bands` 单独合并）。
- **实测**：该文档碰撞 **372 → 5**（与源稿自身基线同量级）。

### B7 双绘制副本（假粗 / 阴影 / 叠印）被当作文本合成两遍

- **现象**：第 11 页页眉 `About Google.org` 的 block 文本变成 `AAbboouutt GGooooggllee..oorrgg`。
- **根因**：源文档用两次绘制模拟假粗（op 399 与 op 17450，偏移 0.26pt / 1.06pt），两次都进 block，overlay 把每个字形画两遍。PDFium 自己会合并，所以它的抽取看起来是干净的。
- **落点**：`pass3_layout._absorb_double_draws` —— 同码位/同字体/同字号/位移 ≤1.5pt 的第二次绘制从**文本轨**移除，但把它的 `StreamOpRef` 挂到保留字符的 `extra_op_refs` 上。**不能直接丢弃**：Pass 5 正是靠多个重合的 `stream_op_refs` 判定 faux-bold 并从 clean base 删掉两道笔画，否则底图留重影（ghost 6 → 34，已用 `test_double_strike_faux_bold_inside_form_xobject_zero_ghost` 守住）。
- **回归**：`test_rtl_direction.py` 新增两条（吸收 + 真双写字母不误合并）。

### B8 可读性下限挡死了「放得下」

- **现象**：16/28 文档碰撞、19/28 文档溢出仍劣于 legacy。
- **根因**：`floor_scale_for` 对 8-9pt 正文给出 floor = 1.0（`floor_pt/fs0 >= 1`），求解器**根本无法缩小**；而长 URL / 化学名 / 30pt 表格单元格在 floor 上放不下，只能溢出压字。另外校验用的是 `_boxes()` 的 intent 盒，而表格单元格 intent 高度是整行高（14pt）、实际渲染盒只有一行（9pt）。
- **落点**：[`layout/engine.py`](../src/fidelpdf/layout/engine.py)
  - 两阶段搜索：一阶在可读性下限之上；二阶（下限挡不住时）下探到硬地板 `_HARD_FLOOR_RATIO = 0.5`，击穿绝对下限（`floor_pt`）时记 `WARN_FONT_SCALE_ESCAPE` 留痕；
  - 校验盒改回 **layout_bbox**（真正画进去的盒子）；
  - 逃逸块（`escape != None`）不参与重排，归 Tier-4 压缩阶段所有。

### 附带：mock 长度中性开关

`FIDELPDF_MOCK_TAG=0` 时 mock 原样返回源文本，不加 `[译] ` 前缀 —— 纯排版 A/B 时那 4 个字符会放大溢出计数。默认仍开启，既有断言不受影响。

---

## 五、遗留问题

| 编号 | 问题 | 现状 | 建议 |
| :--- | :--- | :--- | :--- |
| R1 | CJK→拉丁**表格单元格硬溢出**：30pt × 9pt 放 `General Required` 需 2 行（12.3pt）> 9.45pt | 已从 84 降到 **4**（`shandong` 成绩单） | 剩余需「表格行高自适应扩张」或「单元格横向借白」，属 Pass 7 表格专章 |
| R5 | 6 份文档 B 仍略劣于 A（最大 +46 处） | 集中在 mock 前缀放大的 `oxazine` 单份 | 用真实 provider 复跑确认；可挂 `--fail-on-regression` 做灰度门禁 |
| R4 | mock 的 `[译] ` 前缀放大溢出计数 | 已提供 `FIDELPDF_MOCK_TAG=0` | 报告解读以 **A/B 差值**为准 |

---

## 五、复现命令

```bash
# 1. 全量单测（182 条）
.venv/bin/python -m pytest tests/ -q

# 2. 全量 A/B（全页数，只导异常页图片 + IR，附 bbox 叠加图）
.venv/bin/python scripts/ab_benchmark.py --corpus corpus --provider mock \
    --max-pages 0 --images issue --dump-ir issue --debug-bundle

# 2b. 长度中性口径（消除 mock 的 4 字符前缀，纯排版对比）
FIDELPDF_MOCK_TAG=0 .venv/bin/python scripts/ab_benchmark.py --corpus corpus \
    --provider mock --max-pages 0 --images none --dump-ir none

# 3. 代表语种矩阵（真实 provider，24 组合）
.venv/bin/python scripts/lang_matrix_benchmark.py --corpus corpus \
    --langs zh-TW,en,ja,ko,de,es,ar,ru,th,hi,vi,tr \
    --docs bitcoin_peer_to_peer_electronic_cash_en.pdf,shandong_city_service_college_transcript_zh.pdf \
    --max-pages 1 --provider openai

# 4. CI 门禁（退化或失败样本返回非零）
.venv/bin/python scripts/ab_benchmark.py --corpus corpus --provider mock \
    --max-pages 3 --fail-on-regression --fail-on-error
```

---

## 六、第四轮（门禁交付）

第四轮的目标从「修缺陷」转向「把排查能力交付出去」，让后续新增 PDF 时能自动发现并定位问题。

### 新增两个工具

| 工具 | 作用 |
| :--- | :--- |
| [`scripts/corpus_gate.py`](../scripts/corpus_gate.py) | 语料回归门禁：自动发现语料、只看净增缺陷、点名最差页、可与历史基线对比 |
| [`corpus/known_issues.json`](../corpus/known_issues.json) | 已知缺陷基线：老文档停在原地可放行，变差立刻失败；新文档走默认阈值从严 |

### 第四轮修的缺陷

| 编号 | 问题 | 根因 | 落点 |
| :--- | :--- | :--- | :--- |
| D1 | A/B 判定把「源稿自身排版坏」算成翻译退化（22/32 文档永远判退化） | 只比绝对量，没扣源稿基线 | `DocQAReport` 新增 `source_rendered_collisions` / `source_width_oob`，判定改用净增 |
| D2 | 双栏参考文献逐字交错（alkaline 第 13 页 119 处） | PDFium 把同一条目报成两块且**纵向穿插**，Pass 3 出两块后 `_resolve_block_overlaps` 只能压底边，仍各需一整行 | `pass3_layout._merge_intertwined_fragments` 合并交错碎片 |

### 整本口径现状（`corpus/_reports/20261215_114803`，32 份 / ~1000 页）

| 指标 | 数值 |
| :--- | ---: |
| 崩溃文档 | **0** |
| 净增碰撞合计 | **281**（30/32 文档为 0） |
| 溢出块合计 | **1,128** |
| 重影合计 | **27** |
| 净增越界合计 | **0** |
| 判改善 / 判退化 | **24 / 3** |
| 单测 | **212 passed** |

---

## 七、增量回归门禁（新增 PDF 后怎么用）

`scripts/corpus_gate.py` 是面向「后续不断添加文档」的入口。它把 A/B、净增判定、最差页定位
和基线对比合成一条命令：

```bash
# 快速自检（mock，不烧 API，每份前 3 页）
.venv/bin/python scripts/corpus_gate.py --max-pages 3

# 整本（发布前）
.venv/bin/python scripts/corpus_gate.py --max-pages 0

# 与上一轮比，任何指标恶化都点名
.venv/bin/python scripts/corpus_gate.py --max-pages 0 \
    --baseline corpus/_reports/<上一轮时间戳>/summary.json

# 零容忍
.venv/bin/python scripts/corpus_gate.py --strict --max-pages 0
```

**净增语义**：`净增碰撞 = 产出碰撞 − 源稿碰撞`（下限 0）。源稿自身就排得重叠的文档
（`sgs_sds_cr_target_en_de_dual_side.pdf` 源稿 1,634 处、产出 703 处）不会因为我们重译
而反复报警 —— 门禁衡量的是**我们引入了多少新问题**。

**失败时给什么**：

```
┌──────┬────┬──────────┬──────────┬────────┬──────┬──────────────────────────────┐
│ 样本 │ 页 │ 净增碰撞 │ 净增越界 │ 溢出块 │ 重影 │ 最差页                       │
│ …/oxazine… │ 15 │       2 │        0 │      6 │    0 │ p8(col42/ov3/oob1) …        │
└──────┴────┴──────────┴──────────┴────────┴──────┴──────────────────────────────┘
```

每一行都能直接接 `diagnose_pdf.py --pages 8-8` 跳到具体的 block、字号、盒尺寸、是否放得下。

**默认阈值**（按当前语料实测留余量，`--strict` 归零）：净增碰撞 60 / 净增越界 12 / 溢出 220；
重影字符与翻译回退永远零容忍。

**已知缺陷基线 `corpus/known_issues.json`**：语料里有 19 份文档带着已登记的老问题
（stanford 溢出 732、organoids 净增碰撞 170、powder 重影 14…）。门禁对它们取
`max(默认阈值, 登记值)`：停在原地可以通过，**一旦变差立刻失败**；未登记的新文档
完全走默认阈值从严判定。修好一项就把对应数字改小或删掉该键，基线会随代码一起入库。

实测（离线用同一份 summary 跑判定）：

```
现状 32 份                          -> 0 项失败
新文档带 250 净增碰撞                -> 失败并点名该文件
stanford 溢出 732 -> 900            -> 失败并点名「溢出块 900 > 732」
```

**新增文档的正确姿势**：
1. 直接放进 `corpus/01_*` ～ `corpus/05_*` 对应类别（扫描件放 04，多语种放 05）；
2. 跑 `corpus_gate.py --max-pages 0 --baseline <上一轮>`；
3. 若有失败项，按输出里的「最差页」跑 `diagnose_pdf.py`；
4. 定位到根因后加一个单测（本仓库 209 条测试都是这么长出来的）；
5. 若确认是暂不修的老问题，登记进 `corpus/known_issues.json`（**宁可登记也不要让门禁常红**）。
