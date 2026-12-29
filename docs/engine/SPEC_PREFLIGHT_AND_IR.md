# FidelPDF 详细架构规格：PreFlightRouter 与中间持久层契约（v1.2）

> [!NOTE]
> 现行代码唯一事实标准详见 [DESIGN_SPEC.md](./DESIGN_SPEC.md)（含已落地的 `ocr_inpainted` 视觉通道及 `h_dividers`/`ocr_line_bboxes` 字段）。本文档为 [ENGINE_PRD_v1.md](./ENGINE_PRD_v1.md)（v1.2）的下钻契约，重点定义 **Pass 1 (`PreFlightRouter`)** 至 **中间持久层 (`source_ref.pdf` + `clean_base.pdf` + `base_ir.json` / `ir_{lang}.json`)** 的判定算法与数据结构。
>
> **已锁定核心架构决策**：
> 1. **持久化派生模型**：采用**单文件派生（方案 A）**——Pass 1~5 输出 `source_ref.pdf` + `clean_base.pdf` + `base_ir.json`；每个目标语种派生独立 `ir_{lang}.json`。
> 2. **“锁定恢复原文”策略**：采用**完美保真 + 多语种写时拷贝隔离**——支持按页/按块从 `source_ref.pdf` 无损恢复原 PDF 原始字形流，零字体替换失真，且多语种并发微调互不污染底板。

---

## Part 1：Pass 1 `PreFlightRouter` 判定逻辑与数据结构

### 1.1 设计目标与性能预算
- **核心职责**：在进入重度流解析与 LLM 翻译前，以极低开销完成**文档级准入校验**与**逐页体检分流**，杜绝“双层扫描重影、CMap 乱码硬翻、转曲漏翻、矢量插图误判”。
- **性能红线**：纯 CPU 单页体检耗时 **`≤ 15 ms/页`**（100 页文档 `< 1.5s`）。

### 1.2 文档级准入检查（Document Gatekeeper）
使用 `pikepdf` + `pypdfium2` 打开输入文件，按序执行：

1. **格式与损坏校验**：无法解析 PDF Header / Cross-Reference 表时，立即抛出 `ERR_INVALID_PDF`（HTTP 400）。
2. **加密三态判定**：
   - `unencrypted`：正常放行。
   - `owner_locked_only`：存在权限密码但打开密码为空（`pikepdf.open(path, password="")` 成功且 `pdf.is_encrypted == True`）→ 正常放行并记录文档级告警 `WARN_PERMISSION_STRIPPED`。
   - `encrypted_locked`：需要非空用户打开密码 → 立即熔断终止，返回 `ERR_PDF_ENCRYPTED`（HTTP 422）。
3. **动态表单与页数扫描**：
   - 若 `/AcroForm` 含 `/XFA` 流：记录 `WARN_XFA_UNSUPPORTED`。
   - 若 `page_count > 500`：开启分片调度标记 `chunked_execution = true`（按 20 页/批流式回收内存）。

---

### 1.3 页面级多维特征采集（`PagePreflightMetrics`）
对每一页应用 `/CropBox`（缺省取 `/MediaBox`）计算有效视口面积 `page_area`，递归遍历页面对象树（含嵌套 `Form XObject`），按绘制先后顺序（`z_index` 从底到顶）单遍采集 4 类核心信号：

#### (1) 图像覆盖信号
- 计算所有 `FPDF_PAGEOBJ_IMAGE` 在裁剪视口内的有效交集框：
  - `max_image_coverage`：单张最大图片面积 / `page_area`（范围 `[0.0, 1.0]`）。
  - `total_image_coverage`：页面图片并集面积（网格采样近似） / `page_area`。
  - `candidate_image_bboxes`：视觉宽高均 `≥ 80pt` 的图片包围盒及各自 `z_index`（供遮挡检测与 `native_mixed` 记录）。

#### (2) 不可见字符与 `invisible_ocr_layer` 判定（防“伪双层扫描 PDF”重影 & 防纯透明占位符误判）
遍历所有 `FPDF_PAGEOBJ_TEXT`，提取非空白字符总数 `total_non_ws_chars`。单个字符定义为**“不可见字符”**当且仅当满足以下任一：
1. **`Tr == 3`**：PDF 标准隐形文本渲染模式（注：**排除 `Tr == 7`**，防止将画册封面“文字裁剪路径填渐变底图”的可见艺术字误判为隐形字）。
2. **图形状态全透明**：结合渲染模式配对校验——填充文字（`Tr ∈ {0, 4}`）满足 `ExtGState.ca == 0`；描边文字（`Tr ∈ {1, 5}`）满足 `ExtGState.CA == 0`；填充加描边（`Tr ∈ {2, 6}`）同时满足 `ca == 0` 且 `CA == 0`（工程浮点容差 `< 0.01`）。
3. **后续绘制的不透明大图遮挡**：文字 `bbox` 完全落在**后续绘制**（展平后全局 `z_index` 更大）的**不透明大图**（覆盖面积 `≥ 50%` 页面、`ExtGState.ca ≥ 0.95` 且图像自身无透明镂空 `/Mask` 或全透 `/SMask`）的**可见区域**（`img_bbox ∩ current_clip_bbox ∩ page_crop_box`，工程边缘容差 `IoA ≥ 0.95`）内。

页面级 `invisible_ocr_layer` 合取判定公式：
- `(total_non_ws_chars >= 10)`
- **且** `(invisible_char_count / total_non_ws_chars >= 0.80)`
- **且** `(页面存在覆盖面积 >= 50% 的图像)`
- **且** `(不可见文字中，至少一部分与该 >= 50% 大图的可见空间范围重叠)`

剔除上述不可见字符后，得到真实可见非空白字符数 `visible_non_ws_chars`。

#### (3) 两层乱码与高风险字体审计（防图标字体误杀 & 精准定位问题字体）
- **第一层（快速过滤：字符码点统计 + 上下文豁免 + 少字页分层降敏）**：
  - **PUA 双重排除**：(a) 字体名匹配已知符号/图标库（`Wingdings|Webdings|Symbol|ZapfDingbats|FontAwesome|MaterialIcons|Dingbats|Iconfont`）；(b) 上下文排除行首孤立单个 PUA 项目符号（如 `[PUA] 正文`）。豁免字符记入 `exempt_symbol_chars`，有效分母定义为 `effective_visible_chars = max(visible_non_ws_chars - exempt_symbol_chars, 0)`（若 `effective_visible_chars == 0`，乱码率记为 `0.0`）。
  - **异常码点 (`bad_codepoint_ratio`)**：统计 `U+FFFD`、控制字符（除 `\t\n\r`）及未豁免 PUA 字符占 `effective_visible_chars` 的比例。
  - **按字数三档平滑门槛（消除极少字封面盲区）**：
    - 常规页（`effective_visible_chars >= 50`）：比例 `> 15%`；
    - 少字页（`15 <= effective_visible_chars < 50`，如目录/扉页）：比例 `> 30% 且异常字符数 >= 8`；
    - 极少字页（`1 <= effective_visible_chars < 15`，如章节封面大标题）：比例 `> 50% 且异常字符数 >= 4`（1~3 个零星异常字符不触发整页熔断，交由下游区块级 `WARN_FONT_GARBLED_LOCKED` 局部锁定）。
- **第二层（精准定位：字体字典级结构审计）**：
  对页面实际承载可见字符的每个字体资源（`/Resources/Font` 及嵌套 Form），按以下规则判定是否为**高风险不可逆字体（`high_risk_font`）**：
  1. 存在非空且有效映射的 `/ToUnicode` CMap → **安全**；
  2. 无 `/ToUnicode` 的简单字体（`Type1 / TrueType`）：`/Encoding` 为标准编码（`WinAnsi / MacRoman / Standard`），或 `/Differences` 内字形名均属标准 **Adobe Glyph List (AGL)** → **安全**；若 `/Differences` 含大量自定义编号名（如 `/g12, /C01`）→ **高风险 (`custom_differences_unmapped`)**；
  3. 无 `/ToUnicode` 的 `Type3` 字体且自定义 `/Differences` 非标准 AGL → **高风险 (`type3_custom_unmapped`)**；
  4. 无 `/ToUnicode` 的 `Type0 / CIDFont`：若 `/Ordering` 为公开标准字符集（`GB1/CNS1/Japan1/Korea1`）且配标准预定义 CMap（如 `UniGB-UTF16-H`）→ **安全**；若为 `/Identity-H` / `/Identity-V` 或未知自定义 Ordering 且缺配套 CMap → **高风险 (`cid_missing_cmap`)**。
  - 统计 **`high_risk_font_char_ratio`**（落在高风险字体上的非豁免可见字符占 `effective_visible_chars` 的比例，适用与第一层完全一致的三档字数门槛），并输出精确问题字体清单 `suspect_fonts: [{ font_key, base_font, reason, char_count }]` 供下游局部锁块或定向修复。

#### (4) 转曲文字几何聚类特征（`outlined_curves`，防 CAD/矢量插图误判）
当 `visible_non_ws_chars < 15` 时，扫描所有路径对象（`FPDF_PAGEOBJ_PATH`）：
- **类字形路径（`glyph_like_path`）合取定义**：
  1. 渲染方式为填充路径（Fill，`f / f*`，排除纯描边 `S` 的 CAD 线条与表格框）；
  2. 可见 `bbox` 宽、高均 ∈ `[2.0pt, 72.0pt]`，且宽高比 ∈ `[0.1, 8.0]`；
  3. 包含多子路径镂空 **或** 包含贝塞尔曲线段（`c / v / y`）；
  4. 路径总节点数 `≥ 6`（排除简单 4 顶点矩形色块）。
- **页面级 `outlined_curves` 合取判定**：
  - `(visible_non_ws_chars < 15)` **且** `(glyph_like_paths >= 200)` **且** `(行带数 >= 2)` **且** `(落在行带内的类字形路径占比 line_cluster_ratio >= 0.50)`。

---

### 1.4 页面分诊决策瀑布流（短路优先级匹配）

每页按以下 **0 → 7 严格短路顺序** 判定唯一 `page_type` 及路由通道（`route_channel`）：

| 优先级 | `page_type` | 量化触发条件 | `route_channel` | Phase 1 行为与告警码 |
| :---: | :--- | :--- | :---: | :--- |
| **0** | `out_of_range_bypass` | 指定了 `--pages` 且当前页不在目标范围内 | `bypass_clean` | 原页零开销直通保留入 `clean_base.pdf`（若开启 `--slice-only` 则导出时裁剪剔除），**无告警** |
| **1** | `invisible_ocr_layer` | `total_non_ws_chars >= 10` 且 `invisible_char_ratio >= 0.80` 且 `max_image_coverage >= 0.50` 且 `invisible_overlaps_large_image == true` | `bypass_visual` | 丢弃隐形层不解析，原页完整保留入 `clean_base.pdf`；记 `WARN_INVISIBLE_OCR_SKIPPED`（Phase 2 走 OCR+LaMa） |
| **2** | `scan_or_image` | `visible_non_ws_chars < 15` 且 (`max_image_coverage >= 0.70` 或 `total_image_coverage >= 0.80`) | `bypass_visual` | 原页完整保留入 `clean_base.pdf`；记 `WARN_SCAN_PAGE_SKIPPED`（Phase 2 走 OCR+LaMa） |
| **3** | `outlined_curves` | `visible_non_ws_chars < 15` 且 `glyph_like_paths >= 200` 且 `line_band_count >= 2` 且 `line_cluster_ratio >= 0.50` | `bypass_visual` | 设计师转曲文字页，原页保留；记 `WARN_OUTLINED_TEXT_SKIPPED`（Phase 2 走视觉通道） |
| **4** | `blank_or_graphic` | `visible_non_ws_chars == 0`（且未命中 0~3，如纯留白页、纯几何线条分隔页、纯插画无字页） | `bypass_clean` | 原页零开销直通保留入 `clean_base.pdf`，跳过 Pass 2~7，**无告警** |
| **5** | `cmap_garbled` | 任一乱码率（`bad_codepoint_ratio` 或 `high_risk_font_char_ratio`）超三档阈值：`>=50`字 `> 0.15`；`15~49`字 `> 0.30 且 >= 8字`；`1~14`字 `> 0.50 且 >= 4字` | `bypass_visual` | 整页乱码熔断，原页保留防输出乱码垃圾；记 `WARN_CMAP_GARBLED_BYPASSED` 并附带 `suspect_fonts` |
| **6** | `native_mixed` | 满足原生可见文本条件，且 `len(candidate_image_bboxes) >= 1`（存在 `≥ 80pt × 80pt` 内嵌图） | `native_vector` | 原生文字走 Pass 2~9；大图登记至 `page.image_blocks`（供 Phase 2 局部图文擦除） |
| **7** | `native` | 其余正常含可见原生字符流的页面 | `native_vector` | 全流程走 Pass 2~9 原生矢量解析与重排通道 |

> [!TIP]
> **局部小范围乱码的细粒度兜底（防“一颗老鼠屎坏一锅粥”）**：
> 当某页属于 `native` 或 `native_mixed`（整页乱码率未超阈值），但页内**个别特定字体或小区块**命中无映射乱码（例如页脚某个特殊徽标字体缺失 CMap）时，整页**不熔断**；而是在 Pass 2/4 将该区块单独标记为 `base_locked: true, locked: true` + `block.warnings = ["WARN_FONT_GARBLED_LOCKED"]`，在 `clean_base.pdf` 中原样保留其原始字形，其余正常段落照常翻译！

---

### 1.5 `PreFlightRouter` 输出数据结构定义

`PreFlightRouter` 产出的结果一方面驱动流水线分流，另一方面直接持久化进 `base_ir.json`，便于 Golden Benchmark 回归分析与前端状态展示：

```json
{
  "doc_preflight": {
    "encryption_status": "owner_locked_only",
    "has_acroform": false,
    "has_xfa": false,
    "chunked_execution": false,
    "doc_warnings": ["WARN_PERMISSION_STRIPPED"]
  },
  "page_preflight_example": {
    "page_index": 0,
    "page_type": "native_mixed",
    "route_channel": "native_vector",
    "warnings": [],
    "metrics": {
      "total_non_ws_chars": 428,
      "visible_non_ws_chars": 420,
      "exempt_symbol_chars": 8,
      "invisible_char_ratio": 0.0,
      "bad_codepoint_ratio": 0.0,
      "high_risk_font_char_ratio": 0.0,
      "max_image_coverage": 0.32,
      "total_image_coverage": 0.32,
      "large_image_count": 1,
      "glyph_like_path_count": 12,
      "has_line_clusters": false,
      "suspect_fonts": []
    }
  }
}
```

---

## Part 2：中间持久层（`clean_base.pdf` + `base_ir.json` / `ir_{lang}.json`）契约

### 2.1 任务工作区持久层拓扑（单文件派生模型 — 方案 A）
每个翻译任务在持久化目录（`workspace/{job_id}/`）下固定维护以下产物，天然解耦“底层解析”与“多语种翻译/微调”：

```text
workspace/{job_id}/
├── source_ref.pdf        # 原版只读副本（若原带权限锁则已移除权限锁；供左栏对照、双语拼接及锁定恢复原文按页重剥离）
├── clean_base.pdf        # 共享基准无字底板（按 base_ir.json 剥离所有 base_locked==false 块，只读共享不原地覆写）
├── base_ir.json          # Pass 1~5 产出的语种无关基准模板（ir_kind="base_template"，译文与排版字段为 null）
├── ir_en.json            # 从 base_ir.json 派生的英语工作文件（ir_kind="derived_translation"）
├── clean_base_en.pdf     # [按需生成] 仅当用户在 en 中手动切换某块 locked != base_locked 时写时拷贝生成该语种专属底板
└── ir_de.json            # 一次解析直接派生德语工作文件，零重复解析开销，且与 en 底板完全隔离互不污染
```

> **局部页码范围（`--pages`）默认行为**：默认保留整本 PDF 完整页数与目录锚点，未在范围内的页面在 Pass 1 标记 `page_type = "out_of_range_bypass"` 原样直通写入 `clean_base.pdf`（若需仅裁剪导出选中页，由导出参数 `--slice-only` 控制）。

---

### 2.2 `clean_base.pdf` 剥离边界与“完美保真恢复原文”机制（做法 2 + 写时拷贝隔离）

#### (1) `clean_base.pdf` 静态留存与剥离清单
- **100% 原样留存**：底图/印章（`Do`）、矢量路径/表格框线/渐变（`m/l/c/re/S/f/W/sh`）、独立块级公式（Display Math）、初始 `base_locked == true` 的区块（纯页码、局部乱码保护块）、以及所有 `bypass_*` 通道页面。
- **精准剥离（严禁 `Tr=3` 隐形残留）**：移除所有 `base_locked == false` 待翻译 `Block` 绑定的 `Tj / TJ / ' / "` 文本绘制指令（保留前置 `Tm/Td/Tf` 矩阵与状态栈平衡；跨页共享 `Form XObject` 强制先 Copy-on-Write 克隆再剥离）。若单条 `TJ` 数组跨锁定块与待翻块共享（通过 `tj_slice` 定位），将被剥离切片精确替换为等效 PDF 数值字距位移（`-Δx`，千分之文本空间单位），**严禁使用 `Tr=3` 隐形渲染模式残留原字符，防止成品 PDF 复制/检索混入原语种幽灵字符**。
- **行内公式（Inline Math）无损搬运黑科技**：为杜绝行内公式留在原坐标重影，同时保证译后 100% 原始字形精度，Pass 5 从原内容流剥离行内公式的同时，将其原始指令片段与局部字体资源封装为**微型私有 `Form XObject`（如 `/Fm_p0_b1_keep0`）**挂载于页面 `/Resources/XObject` 中（底板上不调用 `Do` 绘制）；Pass 9 排版回写时，在译文流对应的新坐标处直接执行 `q ... /Fm_p0_b1_keep0 Do Q` 矢量贴回！

#### (2) 前端“锁定恢复原文”增量重剥离与多语种隔离（耗时 `< 30ms/页`）
由于 `ir_{lang}.json` 中每个 `Block` 均持久化保存了初始 `base_locked` 与底层指令映射 `stream_op_refs`（`stream_id` 采用相对于 `source_ref.pdf` 的确定性路径，如 `"main"` 或 `"main/Fm0"`）：
1. **常规微调路径（`locked` 未变更，占 99% 操作）**：改译文、调字号、拖拽框体时，底板文件**完全不动**，直接走 Pass 7~9 重压导出（`< 150ms`）。
2. **切换 `locked` 状态路径（勾选“锁定恢复原文”或取消初始锁定）**：
   - 若某页存在任意区块 `block.locked != block.base_locked`，将该页标记 `has_custom_lock_override = true`（**无需重跑 Pass 1~4**）；
   - 为防止修改共享 `clean_base.pdf` 导致同任务其他语种（如 `ir_de.json`）出现原文与译文重影，系统从 `clean_base.pdf` 写时拷贝派生（或复用已有）当前语种专属 `clean_base_{lang}.pdf`，仅读取 `source_ref.pdf` 中该变更单页的原始流，按 `{ block.stream_op_refs | block.locked == false }` 重新过滤并替换 `clean_base_{lang}.pdf` 对应单页（单页 `pikepdf` 流过滤仅需 `15~30ms`），同步更新 `ir_{lang}.json` 的 `doc_meta.clean_base_pdf = "clean_base_{lang}.pdf"`；若后续全部恢复 `locked == base_locked`，可直接指回共享 `clean_base.pdf`；
   - 前端刷新该页底图，即可 100% 无损呈现原 PDF 的原版字体、字距、CMYK 原色与微排版，Pass 9 自动跳过 `locked == true` 区块的译文绘制。

---

### 2.3 标准化 `ir.json` Schema v1.2（统一模板与派生契约）

- **几何与旋转强契约**：
  - 全部坐标基于应用 `/CropBox` 并按 `/Rotate` 视觉摆正后的**左上角原点坐标系（单位 `pt`，X 向右、Y 向下）**。
  - `src_bbox`：原文紧贴字符包围盒（供左栏高亮对照与碰撞检测参考，只读不改）。
  - `layout_bbox`：可用排版容器盒（表格内取单元格内框减 padding，多栏取栏宽安全边界；前端拖拽调整此框）。
  - `rotation`：视觉坐标系下绕 `layout_bbox` 中心**顺时针旋转角度**，范围 `(-180.0, 180.0]`。
- **`base_template` 与 `derived_translation` 字段契约**：
  - `base_ir.json`（`ir_kind = "base_template"`）：`doc_meta.target_lang`、`doc_meta.doc_summary`、`outlines[].dst_title`、`blocks[].dst_text`、`blocks[].typeset_result` 均为 `null`，`doc_meta.glossary` 为 `{}`。
  - 占位符表达契约：`raw_src_text` 保留未脱敏人类可读原文；`src_text` 与 `dst_text` 保留统一 `{{KEEP_n}}` 占位符（前端编辑器将 `inline_formula` 渲染为原子公式胶囊、文本型保护词支持胶囊展示或解锁编辑；Pass 7/9 将文本型 `{{KEEP_n}}` 展开为字面量测宽排印，将 `inline_formula` 按 `bbox_size` 预留行内盒并调用 `xobj_id` 绘制）。

```json
{
  "schema_version": "1.2",
  "ir_kind": "derived_translation",
  "ir_revision": 1,
  "job_id": "job_20261201_001",
  "doc_meta": {
    "source_pdf": "source_ref.pdf",
    "clean_base_pdf": "clean_base.pdf",
    "source_lang": "zh",
    "target_lang": "en",
    "preset": "brochure_manual",
    "page_count": 24,
    "doc_summary": "XR-900 工业防水设备安装与参数说明",
    "glossary": { "防水等级": "Waterproof Rating" },
    "preflight": {
      "encryption_status": "unencrypted",
      "has_acroform": false,
      "has_xfa": false,
      "chunked_execution": false,
      "doc_warnings": []
    }
  },
  "outlines": [
    { "id": "bm_0", "src_title": "1. 安全说明", "dst_title": "1. Safety Instructions", "target_page": 0, "dest_raw": null, "children": [] }
  ],
  "pages": [
    {
      "page_index": 0,
      "width": 595.28,
      "height": 841.89,
      "media_box": [0.0, 0.0, 595.28, 841.89],
      "crop_box": [0.0, 0.0, 595.28, 841.89],
      "page_rotation": 0,
      "has_custom_lock_override": false,
      "preflight": { "page_type": "native_mixed", "route_channel": "native_vector", "warnings": [], "metrics": {} },
      "runtime_warnings": [],
      "foreground_overlays": [],
      "image_blocks": [
        { "id": "p0_img1", "bbox": [310.0, 200.0, 540.0, 420.0], "z_index": 5, "needs_ocr": false }
      ],
      "table_grids": [
        {
          "id": "p0_tbl1",
          "bbox": [50.0, 450.0, 545.0, 720.0],
          "row_count": 6,
          "col_count": 4,
          "uniform_row_font_sync": true,
          "cells": [
            { "cell_id": "p0_tbl1_r0_c0", "row": 0, "col": 0, "rowspan": 1, "colspan": 1, "bbox": [50.0, 450.0, 170.0, 485.0], "padding": [4.0, 6.0, 4.0, 6.0] }
          ]
        }
      ],
      "blocks": [
        {
          "id": "p0_b1",
          "source_layer": "vector_text",
          "block_type": "paragraph",
          "table_cell_ref": "p0_tbl1_r0_c0",
          "flow_link": { "group_id": "flow_1", "part_index": 0, "total_parts": 2, "char_ratio": 0.58 },
          "reading_order": 1,
          "src_bbox": [56.0, 456.0, 128.0, 474.0],
          "layout_bbox": [56.0, 454.0, 164.0, 481.0],
          "rotation": 0.0,
          "writing_mode": "horizontal",
          "stream_op_refs": [{ "stream_id": "main", "op_indices": [14, 15], "tj_slice": null }],
          "raw_src_text": "工作温度范围 -40°C 至 +85°C",
          "src_text": "工作温度范围 {{KEEP_0}} 至 {{KEEP_1}}",
          "protected_tokens": {
            "{{KEEP_0}}": { "text": "-40°C", "kind": "measurement", "xobj_id": null, "bbox_size": null, "baseline_offset": 0.0 },
            "{{KEEP_1}}": { "text": "+85°C", "kind": "measurement", "xobj_id": null, "bbox_size": null, "baseline_offset": 0.0 }
          },
          "dst_text": "Operating temp range {{KEEP_0}} to {{KEEP_1}}",
          "style": {
            "original_font_name": "SourceHanSansSC-Bold",
            "font_family": "sans",
            "is_bold": true,
            "is_italic": false,
            "font_size": 10.5,
            "color_rgb": [30, 35, 45],
            "color_cmyk": [0.75, 0.65, 0.50, 0.40],
            "bg_color_rgb": [245, 247, 250],
            "align": "left",
            "valign": "middle",
            "line_height": 1.2
          },
          "spans": [],
          "warnings": [],
          "typeset_result": {
            "fitted_font_size": 9.5,
            "fitted_line_height": 1.15,
            "letter_spacing": 0.0,
            "lines": ["Operating temp range", "-40°C to +85°C"],
            "warning": null
          },
          "user_edited": false,
          "custom_font_size": false,
          "base_locked": false,
          "locked": false
        }
      ]
    }
  ]
}
```
