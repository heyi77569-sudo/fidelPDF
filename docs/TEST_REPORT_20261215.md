# 真实语料 A/B 与代表语种矩阵测试报告（2026-12-15）

> 语料：`corpus/01_*` ～ `corpus/05_*` 共 **32 份 PDF / 约 1,000 页**（归档清单见 [`corpus/rename_manifest.json`](../corpus/rename_manifest.json)）
> 对比：**Arm A** `FIDELPDF_LAYOUT_ENGINE=legacy` vs **Arm B** `FIDELPDF_LAYOUT_ENGINE=global, FIDELPDF_FONT_SCALE_SYNC=doc`
> 报告目录：修复前 `corpus/_reports/20261215_000526/`（仅本机）、修复后 `corpus/_reports/20261215_005731/`（仅本机，被 `.gitignore` 忽略）

---

## 一、结论速览

| 维度 | 结果 |
| :--- | :--- |
| 单测 | **179 passed**（新增 23 条回归：代理项 3 / RTL 10 / 布局兜底 5 / 其余 5） |
| 全量 A/B 稳定性 | 修复前 **28/32 成功、4 份崩溃** → 修复后 **32/32 成功、0 崩溃** |
| 渲染字形碰撞（28 份同口径） | Arm B **19,418 → 14,564（−25%）**，B−A 差距 **+6,046 → +1,192（−80%）** |
| 溢出块（28 份同口径） | Arm B **3,528 → 1,687（−52%）**，B−A 差距 **+2,035 → +194（−90%）** |
| 语种矩阵（12 语种 × 2 样本） | 通过 **11/24 → 13/24**；**空译文 0 条、缺字形 0 个**（12 语种全覆盖） |
| 遗留 | Arm B 仍在 14/28 文档的碰撞、18/28 文档的溢出上劣于 Arm A；CJK→拉丁表格单元格存在不可放大内容的硬溢出 |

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

## 四、遗留问题（未在本轮修复）

| 编号 | 问题 | 影响 | 建议 |
| :--- | :--- | :--- | :--- |
| R1 | **CJK→拉丁语种表格单元格硬溢出**：30pt 宽 × 9pt 高的单元格放 `General Required` 需要 2 行（12.3pt）> 9.45pt 容差；即使降到 floor 6pt 也放不下 | `shandong` 成绩单 6/157 块；语种矩阵 `de/th/hi/es/ru` 判 FAIL | 需要「表格行高自适应扩张」或「单元格横向借白」能力，属 Pass 7 表格专章改造 |
| R2 | **Arm B 仍劣于 Arm A**：14/28 文档碰撞、18/28 文档溢出高于 legacy | `FIDELPDF_LAYOUT_ENGINE=global` 暂不宜作为默认 | 继续收敛 `feasible_curve` 与 fitter 的盒基准一致性；可先用 `--fail-on-regression` 做灰度门禁 |
| R3 | `total_width_oob` 在 9/28 文档上 B > A（+55） | 借沟槽宽度时右边距越界 | 与 R2 同源，优先修 `_horizontal_clearance` 的上界 |
| R4 | mock provider 的 `[译] ` 前缀会放大溢出计数 | 绝对溢出数偏大 | 报告解读时以 **A/B 差值**为准，不看绝对值 |

---

## 五、复现命令

```bash
# 1. 全量单测（179 条）
.venv/bin/python -m pytest tests/ -q

# 2. 全量 A/B（全页数，只导异常页图片 + IR，附 bbox 叠加图）
.venv/bin/python scripts/ab_benchmark.py --corpus corpus --provider mock \
    --max-pages 0 --images issue --dump-ir issue --debug-bundle

# 3. 代表语种矩阵（真实 provider，24 组合）
.venv/bin/python scripts/lang_matrix_benchmark.py --corpus corpus \
    --langs zh-TW,en,ja,ko,de,es,ar,ru,th,hi,vi,tr \
    --docs bitcoin_peer_to_peer_electronic_cash_en.pdf,shandong_city_service_college_transcript_zh.pdf \
    --max-pages 1 --provider openai

# 4. CI 门禁（退化或失败样本返回非零）
.venv/bin/python scripts/ab_benchmark.py --corpus corpus --provider mock \
    --max-pages 3 --fail-on-regression --fail-on-error
```
