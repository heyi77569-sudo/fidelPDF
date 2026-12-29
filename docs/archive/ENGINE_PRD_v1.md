# FidelPDF Core Engine & 微调工作台 — 产品需求文档（PRD v1.2）

> [!NOTE]
> - **文档性质**：Phase 1 **施工级研发与验收 PRD**（现行代码唯一事实标准已演进汇总于 [DESIGN_SPEC.md](./DESIGN_SPEC.md)，差异与待做清单见 [PRD_GAP_AND_ROADMAP.md](./PRD_GAP_AND_ROADMAP.md)）。
> - **关联文档**：上游商业战略详见 [REQUIREMENTS_AND_STRATEGY.md](./REQUIREMENTS_AND_STRATEGY.md)；Pass 1 体检算法细节与中间持久层完整契约详见 [SPEC_PREFLIGHT_AND_IR.md](./SPEC_PREFLIGHT_AND_IR.md)。
> - **核心目标**：交付一套**纯 CPU 可运行、零 AGPL 依赖、输出“无字底板 + 可派生编辑 IR + 高清矢量 PDF”**的核心翻译引擎，并附带**本地 Web 双栏可视化微调调试台**（既是 Phase 1 的高效排错工具，也是未来 SaaS 编辑器的直接雏形）。

---

## 1. Phase 1 范围界定（Scope & Non-Goals）

### 1.1 本期必须交付（In-Scope）
1. **核心 Python 引擎包（`fidelpdf`）**：支持 CLI 命令行调用与 Python SDK / FastAPI 异步调用。
2. **原生 PDF 无损底板剥离与原稿留存**：持久化 `source_ref.pdf`（只读原稿副本）与 `clean_base.pdf`（无字底板），100% 保留底图、渐变、矢量表格框线、印章图像、目录书签与块级数学公式；行内公式封装为私有 `Form XObject` 随译文重排。
3. **标准化 IR v1.2（基准模板 + 多语种派生）**：统一左上角视觉坐标系，分离 `src_bbox`（原文只读锚点）与 `layout_bbox`（可拖拽排版容器），Pass 1~5 输出 `base_ir.json`，Pass 6~9 按目标语种派生 `ir_{lang}.json`。
4. **防误译云端 LLM 翻译器**：OpenAI 协议兼容（支持 Gemini / DeepSeek / OpenAI / Ollama），含 Two-Pass 术语提取、数字/型号强校验与本地缓存。
5. **弹性排版与矢量回写**：基于 `uharfbuzz` + `fontTools` 子集化嵌入，支持 `mono`（覆盖版）、`dual_side`（左右双语）、`dual_alt`（逐页交替）三种导出。
6. **本地 Web 微调工作台（轻量调试版）**：上传 PDF → 实时 SSE 逐页预览 → 双栏同步高亮 → 鼠标拖拽/改字/调字号/锁定恢复原文 → 毫秒级重压导出成品 PDF。

### 1.2 本期明确不做（Non-Goals）
- ❌ 不做用户登录、权限、支付充值、点数账本与云端多租户集群；
- ❌ 不做扫描件/漫画 `LaMa` GPU 背景擦除与图片内嵌文字重绘（IR 与路由预留字段，Phase 2 接入）；
- ❌ 不做 Electron/Tauri 桌面端打包与 Word/PPT 非 PDF 格式解析。

---

## 2. 升级版 9 步分诊汇合流水线（逐页分流 + 基准模板派生多语种）

为应对现实中“电子字与扫描/空白/乱码页混装”的复杂文件，并同时支持**“一次解析派生多国语言”**与**“网页端微调毫秒级重压导出”**，流水线先过**文档级准入守卫**，再在 **Pass 1 按页分流三通道**，于 **`source_ref.pdf + clean_base.pdf + base_ir.json` 汇合**：

```mermaid
flowchart TD
    A["输入原版 PDF"] --> GATE{"文档级准入检查 (Gatekeeper)"}
    GATE -->|"损坏 / 打开密码加密"| ERR["立即熔断报错 (ERR_INVALID_PDF / ERR_PDF_ENCRYPTED)"]
    GATE -->|"准入放行"| B{"Pass 1: PreFlightRouter (逐页体检三通道分流)"}

    B -->|"native_vector (native / native_mixed)"| C["Pass 2: StreamAndLayoutParser (PDFium + pikepdf 双轨解剖)"]
    C --> D["Pass 3: BlockAndTableRebuilder (多栏合段 + 表格网格识别)"]
    D --> E["Pass 4: ElementGuard (块级/行内公式分流 + 型号/金额占位)"]
    E --> F["Pass 5: CleanBaseExtractor (剥离旧字指令, 行内公式转私有 XObject)"]

    B -->|"bypass_clean (空白/纯插画/页码范围外)"| BC["零告警原页直通保留"]
    B -->|"bypass_visual (隐形层/扫描/转曲/乱码页)"| BV["Phase 1 安全旁路原样保留 + 记 WARN_* (Phase 2 接 OCR + LaMa)"]

    F --> M["语种无关基准持久层: source_ref.pdf + clean_base.pdf + base_ir.json"]
    BC --> M
    BV --> M

    M --> G["Pass 6: ContextTranslator (派生 ir_{lang}.json + 术语预扫 + 并发翻译 + 数值校验)"]
    G --> H["Pass 7: AdaptiveTypesetter (HarfBuzz 测宽 + 缩字/LLM缩句联动)"]
    EDIT["网页活画布微调 (改字/调框/调字号 <150ms; 切换锁定额外单页重剥离 <30ms)"] -.->|"跳过 Pass 1~6"| H
    H --> I["Pass 8: FontSubsetter (CIDFontType2 子集化 + ToUnicode CMap)"]
    I --> J["Pass 9: VectorOverlayWriter (叠印矢量译文/行内公式 XObject/书签)"]
    J --> K["输出: ir_{lang}.json + 可复制检索成品 PDF (mono / dual_side / dual_alt)"]
```

> **架构设计亮点**：
> - **防毁图保险丝 + 二期立交桥**：Phase 1 遇到混入合同/手册中的扫描页或乱码页自动走 `bypass_visual` 安全旁路原样保留不瞎印；Phase 2 只需将该通道接入 `OCR + LaMa` 插件，下游 Pass 6~9 与前端画布零改动直接复用。
> - **一次解析多国复用 & 微调捷径**：`base_ir.json` 与语种解耦，新增德语/法语直接从 Pass 6 派生 `ir_de.json`；前端常规改字/拖拽直接跑 **Pass 7~9**（`< 150ms/页`），勾选“锁定恢复原文”仅对变更单页从 `source_ref.pdf` 增量重剥离写时拷贝底板（额外 `< 30ms/页`，总耗时 `≤ 200ms`）。

---

## 3. 攻克底层核心难关：`pypdfium2` 与 `pikepdf` 坐标-指令映射方案

直接使用 `pypdfium2` 拿坐标、再拿 `pikepdf` 删内容流会遇到“底层指令无坐标、无明文 Unicode、`TJ` 数组混装锁定字符与待翻字符”的工程深坑。Phase 1 规定统一采用**“轻量状态机追踪 + 操作符级安全切分”**方案：

1. **双轨对齐机制**：
   - **主轨（`pikepdf` Content Stream Interpreter）**：递归解析页面内容流及嵌套 `Form XObject`，维护图形状态栈（CTM `cm`、文本矩阵 `Tm/Td/TD/T*`、当前字体 `Tf`、字号与渲染模式 `Tr`），为每一条 `Tj` / `TJ` / `'` / `"` 文本绘制指令生成相对于 `source_ref.pdf` 的确定性路径索引 `stream_op_refs = [{ stream_id, op_indices, tj_slice }]`（如 `"main"` 或嵌套路径 `"main/Fm0"`），并计算其空间锚点与字符序列。
   - **辅轨（`pypdfium2`）**：提取精确的渲染级字符 Unicode、紧贴字符包围盒（`src_bbox`）、RGB/CMYK 颜色与字体族样式，作为逻辑合段、颜色克隆与阅读顺序的黄金标准。
   - **匹配绑定**：通过顺序对齐 + 空间 IoU 重叠校验，将每个逻辑 `Block` 反向绑定到对应的 `stream_op_refs`。
2. **`TJ` 混合数组防误删与零幽灵字符规则**：
   - **整条待翻**：若一条 `TJ` 指令内全部字符均属于待翻译 `Block`（`locked == false`），直接移除该绘制操作（保留前置 `Tm/Td` 矩阵变更，不破坏后续文字坐标）；若其中含**句内行内公式（Inline Math）**，随整段一并从 `clean_base.pdf` 剥离，并将行内公式切片单独封装为私有 `Form XObject`（`/Fm_{block_id}_keep{n}`）供 Pass 9 按译文新坐标贴回，杜绝旧坐标双影。
   - **跨锁定块与待翻块共享 `TJ`**：若单条 `TJ` 同时跨越 `locked == true` 区块（如锁定页码/表头）与 `locked == false` 待翻区块，通过 `tj_slice` 仅剥离待翻子切片，并将被删字形的精确推进宽度换算为 PDF 数值字距偏移（`-Δx`，千分之文本空间单位）原位写入 `TJ` 数组——**严禁使用 `Tr=3` 隐形渲染模式残留原字符**（否则会导致成品 PDF 复制与检索混入原语种幽灵文本），**严禁破坏图形状态栈 `q/Q/cm`**。
3. **跨页共享 `Form XObject` 写时拷贝保护（Copy-on-Write）**：画册与手册常在多页间共用同一个模板 `Form XObject`（如页眉组件、参数框）。当该对象被 `> 1` 个页面引用时，`CleanBaseExtractor` **严禁原地删改共享对象**，必须先深拷贝克隆为当前页私有 `Form XObject` 再剥离文本指令。
4. **绝对保护红线**：`CleanBaseExtractor` 绝不修改或删除任何 `Do`（图像/印章 XObject）、`m/l/c/re/S/f/W/sh`（矢量表格线、裁切路径、背景色块与渐变）指令。

---

## 4. Pass 1 准入检查与页面体检路由阈值（PreFlightRouter）

先执行**文档级准入检查**（文件损坏抛 `ERR_INVALID_PDF`；需打开密码抛 `ERR_PDF_ENCRYPTED`；仅带权限锁自动解密记 `WARN_PERMISSION_STRIPPED`；含动态 XFA 记 `WARN_XFA_UNSUPPORTED`），再对每页按 **0 → 7 短路顺序**判定 `page_type` 与 `route_channel`（完整特征公式与字体字典二级审计见 [SPEC_PREFLIGHT_AND_IR.md](./SPEC_PREFLIGHT_AND_IR.md)）：

| 优先级 | 判定类型 (`page_type`) | 量化判定规则（按顺序短路匹配） | 路由通道 (`route_channel`) | Phase 1 处理行为与标准告警码 |
| :---: | :--- | :--- | :---: | :--- |
| **0** | `out_of_range_bypass` | 指定了 `--pages` 且当前页不在目标范围内 | `bypass_clean` | 原页零开销直通保留入 `clean_base.pdf`（`--slice-only` 时裁剪），无告警 |
| **1** | `invisible_ocr_layer` | `total_non_ws_chars >= 10` 且不可见字符（`Tr==3` / 全透明 / 被后续不透明大图遮挡）占比 `≥ 80%` 且与 `≥ 50%` 面积大图重叠 | `bypass_visual` | 丢弃隐形层不解析，原页完整保留；记 `WARN_INVISIBLE_OCR_SKIPPED` |
| **2** | `scan_or_image` | 可见非空白字符 `< 15` 且（单图最大覆盖 `≥ 70%` 或多图并集覆盖 `≥ 80%`） | `bypass_visual` | 原页完整保留入 `clean_base.pdf`；记 `WARN_SCAN_PAGE_SKIPPED` |
| **3** | `outlined_curves` | 可见非空白字符 `< 15` 且类字形填充路径 `≥ 200` 且行带数 `≥ 2`、行带聚集率 `≥ 50%` | `bypass_visual` | 设计师文字转曲页，原页保留；记 `WARN_OUTLINED_TEXT_SKIPPED` |
| **4** | `blank_or_graphic` | 可见非空白字符 `== 0`（且未命中 0~3，如纯留白页、几何分隔页、无字插画页） | `bypass_clean` | 原页零开销直通保留，跳过 Pass 2~7，无告警 |
| **5** | `cmap_garbled` | 豁免图标字体后，异常码点率或高风险无映射字体字符率超三档阈值（`≥50`字 `>15%`；`15~49`字 `>30% 且 ≥8字`；`1~14`字 `>50% 且 ≥4字`） | `bypass_visual` | 整页乱码熔断防输出乱码垃圾；记 `WARN_CMAP_GARBLED_BYPASSED` |
| **6** | `native_mixed` | 满足原生可见文本条件，且存在视觉宽高均 `≥ 80pt` 的内嵌图片对象 | `native_vector` | 原生文字走 Pass 2~9；大图记入 `image_blocks` 供 Phase 2 局部擦除 |
| **7** | `native` | 其余正常含可见原生字符流的页面（局部个别乱码块单独锁块记 `WARN_FONT_GARBLED_LOCKED`） | `native_vector` | 全流程原生矢量通道处理 |

---

## 5. 标准化中间文档契约（IR JSON Schema v1.2）

### 5.1 统一几何坐标系与双包围盒强契约（消除前后端偏移与高亮错位）
- **基准坐标系**：`base_ir.json` 与 `ir_{lang}.json` 中所有页面的 `width`、`height` 与所有坐标盒 **统一采用应用页面 `/CropBox`（缺省取 `/MediaBox`）裁剪且按页面 `/Rotate`（0°/90°/180°/270°）视觉摆正后的左上角原点坐标系（单位：`pt`，X 向右递增，Y 向下递增）**；`rotation` 为绕 `layout_bbox` 中心顺时针旋转角度 `(-180.0, 180.0]`。
- **双包围盒分离**：`src_bbox` 为只读的原文紧贴字符包围盒（专供左栏原稿高亮对照与碰撞基准）；`layout_bbox` 为可用排版容器盒（右栏拖拽缩放仅修改 `layout_bbox`，绝不污染左栏原文锚点）。
- **职责边界**：前端 `PDF.js` 与 HTML/SVG 交互层零换算直接按视觉坐标绘制；Pass 9 根据原始 `media_box`、`crop_box` 与 `page_rotation` 自动乘以逆仿射变换矩阵写回 PDF 底层流。

### 5.2 IR JSON 数据结构（v1.2，完整字段说明见 [SPEC_PREFLIGHT_AND_IR.md](./SPEC_PREFLIGHT_AND_IR.md)）

Pass 1~5 产出语种无关基准 `base_ir.json`（`ir_kind = "base_template"`），Pass 6 按目标语种派生 `ir_{lang}.json`（`ir_kind = "derived_translation"`）：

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
          "block_type": "title",
          "table_cell_ref": null,
          "flow_link": null,
          "reading_order": 1,
          "src_bbox": [72.0, 100.5, 520.0, 145.0],
          "layout_bbox": [72.0, 100.5, 520.0, 145.0],
          "rotation": 0.0,
          "writing_mode": "horizontal",
          "stream_op_refs": [{ "stream_id": "main", "op_indices": [14, 15], "tj_slice": null }],
          "raw_src_text": "XR-900 工业级防水说明书",
          "src_text": "{{KEEP_0}} 工业级防水说明书",
          "protected_tokens": {
            "{{KEEP_0}}": { "text": "XR-900", "kind": "model", "xobj_id": null, "bbox_size": null, "baseline_offset": 0.0 }
          },
          "dst_text": "{{KEEP_0}} Industrial Waterproof Manual",
          "style": {
            "original_font_name": "SourceHanSansSC-Bold",
            "font_family": "sans",
            "is_bold": true,
            "is_italic": false,
            "font_size": 22.0,
            "color_rgb": [255, 255, 255],
            "color_cmyk": null,
            "bg_color_rgb": null,
            "align": "center",
            "valign": "top",
            "line_height": 1.2
          },
          "spans": [],
          "warnings": [],
          "typeset_result": {
            "fitted_font_size": 20.0,
            "fitted_line_height": 1.15,
            "letter_spacing": 0.0,
            "lines": ["XR-900 Industrial", "Waterproof Manual"],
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

> **设计预留说明**：
> - `source_pdf` & `clean_base_pdf`：`source_ref.pdf` 支撑左栏对照、双语拼接与按页恢复原文；`clean_base.pdf` 供右栏渲染无字底图（若某语种切换 `locked != base_locked`，自动写时拷贝生成 `clean_base_{lang}.pdf`，多语种互不污染）。
> - `table_grids`：同一行单元格开启 `uniform_row_font_sync: true`，排版阶段取同行最小缩放字号对齐，避免表格忽大忽小。
> - `foreground_overlays`：Phase 2 扫描件抠出的半透明红章/签名蒙版路径，导出时覆盖于译文之上。

---

## 6. 核心 Pass 量化业务规则

### 6.1 Pass 3 版面分栏、合段与页眉页脚规则
1. **页眉/页脚识别**：位于页面顶部 `8%` 或底部 `8%` 区域，且在 `≥ 3` 页相同 `y` 坐标（误差 `±5pt`）重复出现或仅含页码正则（如 `- 12 -`、`Page 3 of 20`）的文本块，标记为 `header`/`footer`（纯页码默认 `base_locked: true, locked: true` 跳过翻译）。
2. **多栏阅读顺序重建**：基于垂直投影直方图（XY-Cut 算法）检测宽度 `≥ 12pt` 的纵向空白沟壑切分多栏；栏内按从上到下排序，栏间按从左到右排序（阿语/希伯来语原文档按从右到左）。
3. **行聚合为段落**：相邻两行同时满足以下条件时合并为同一 `Block`：
   - 水平重叠率 `≥ 60%` 且处于同一栏位/同一表格单元格内；
   - 垂直行距 `≤ 1.6 × 当前字号`；
   - 字体大小差 `≤ 1.5pt`、RGB 颜色欧氏距离 `≤ 25`、且前一行未以明确段落终结且显著短行（行宽 `< 栏宽 × 0.72`）。
4. **断词与跨栏/跨页合句（`flow_link` 边界安全契约）**：英文行尾连字符（`-\n`）自动去除拼接；栏尾或页尾未出现句末标点（`. ? ! 。？！：`）且下一栏/下一页首块为有效 `native_vector` 连续文本（非 `bypass_*` 页且在 `--pages` 范围内）时，建立双向 `flow_link`（在 `> 500` 页分片调度时保留跨分片尾块前瞻缓存）。翻译阶段合并为一个逻辑句送入 LLM，译后按 `char_ratio` 在**词边界/标点处安全切分（严禁截断任何 `{{KEEP_n}}` 占位符，并将占位符归属同步分配至对应子块）**。

### 6.2 Pass 4 保护与防误译护栏（ElementGuard）
- **数学公式双轨分流（杜绝译后重影）**：识别字体名命中 `CMMI/CMSY/CMEX/MSAM/MSBM/MATH/SYMBOL/STIX/MT2` 或 Unicode 数学符号块带上下标偏移的片段，按位置严格分流：
  1. **独立块级公式（Display Math）**：整块标记 `base_locked: true, locked: true`，100% 原样保留于 `clean_base.pdf`，不进入翻译流；
  2. **句内行内公式（Inline Math）**：因跨语种翻译后词序与 X/Y 坐标必然改变，**严禁留在 `clean_base.pdf` 旧坐标造成双影重叠**——必须随所在段落一并从底板剥离，由 Pass 5 将其原始绘制片段封装为私有 `Form XObject`（如 `/Fm_p0_b1_keep0`）挂载于页面资源，在 `protected_tokens` 中记录 `kind: "inline_formula"`、`xobj_id`、`bbox_size` 与 `baseline_offset`，由 Pass 9 随译文流按新词序光标位置调用 `Do` 无损矢量贴回。
- **商业硬元素保护与数值语义区分**：
  - **语种无关硬占位（`{{KEEP_n}}`）**：正则锁定 `URL`、邮箱、产品型号/料号（如 `XR-900`、`STM32F407`）、国际认证标识（`CE`/`FCC`/`RoHS`/`ISO 9001`）、带工程/物理单位量值（如 `-40°C`、`±0.02mm`、`IP68`）及带国际货币符号且不含中文数量级的金额（如 `$1,250.50`），支持自定义白名单正则；后置解析器自动兼容归一化偶发空格（如 `{{ KEEP_0 }}`）。
  - **带中文数量级（`万/亿/兆`）及行文序数词**：**不做硬掩码锁死**（允许 `"1.5 亿元"` 自然译为 `"RMB 150 million"`），交由 Pass 6 后置数值等价校验器验证量级零偏差。

### 6.3 Pass 6 并发翻译与防幻觉校验（ContextTranslator）
- **派生机制**：从 `base_ir.json` 深拷贝初始化目标语种 `ir_{lang}.json`（一次解析可直接并发派生多语种）。
- **Pass 6a（预扫描术语表）**：抽取目录 + 前 3 页高频实体，1 次 LLM 请求生成 20~50 条 `glossary`（与用户手动传入的术语表合并，用户术语表优先级更高）。
- **Pass 6b（按页 Batch 并发翻译）**：每页将 10~20 个未锁定 `Block`（含跨页 `flow_link` 合并单元）打包为严格 JSON 映射 `{ "p0_b1": "..." }` 并发请求，携带 `doc_summary + glossary + 上一段译文`。
- **Pass 6c（目录书签 Outlines 同步翻译）**：提取原 PDF 目录树（`outlines`）标题，携带同一份 `glossary` 批量翻译为 `dst_title`，保留原始 `target_page` 与 `dest_raw` 内部锚点。
- **后置硬校验与重试**：
  1. 校验返回的 JSON 键集合与请求 100% 一致；
  2. 校验所有 `{{KEEP_n}}` 占位符 100% 完整无篡改，且未掩码的数值/小数点/百分比满足字面一致或跨语种量级数值等价（如 `1.5亿 == 150 million`）；
  3. 任一校验失败自动对失败的单个 Block 触发最多 **2 次** 重试；若 2 次均失败，回退为原文并在 `block.warnings` 写入 `"WARN_TRANSLATE_FALLBACK"`，**绝不中断整本任务**。

### 6.4 Pass 7 弹性排版阶梯与溢出兜底（AdaptiveTypesetter）
使用 `uharfbuzz` 计算目标字体真实字形宽（遇到 `inline_formula` 按其 `bbox_size` 预留行内盒），按以下严格阶梯自适应目标 `layout_bbox`：
1. **阶梯 1（压缩行距）**：行距从原值逐步压缩，最低至 `1.05`；
2. **阶梯 2（微缩字间距）**：字间距（Tracking）微缩，最低至 `-0.03em`；
3. **阶梯 3（缩放字号）**：等比缩小字号，下限为 `max(原字号 × 0.65, 6.0pt)`；
4. **阶梯 4（LLM 长度约束缩句）**：若缩放至下限仍溢出 `> 10%`，自动触发 1 次 LLM 精炼重写（Prompt 显式限定目标字符数上限为当前可容纳字数的 `90%`）；
5. **最终兜底**：若精炼后依然无法完全塞入：
   - 若 `layout_bbox` 下方存在连续空白区（不碰撞其他区块 `layout_bbox`/`src_bbox` 或 `table_grids` 底线），允许自动向下扩展高度最多 `+25%`；
   - 否则保持最小可读字号 `max(原字号 × 0.65, 6.0pt)` 完整输出（**严禁静默截断丢字**），同步设置 `typeset_result.warning = "WARN_OVERFLOW"` 并追加至 `block.warnings`，供前端微调画布红色高亮提醒。
6. **微调重排优先级规则**：当 `user_edited == true` 时，若用户仅拖拽改变 `layout_bbox` 或修改译文（`custom_font_size == false`），Pass 7 重新计算最优断行与缩放字号；若用户手动指定了字号（`custom_font_size == true`），Pass 7 **严格锁定用户指定字号**仅重算断行，绝不自动缩字覆盖用户意图（支持前端一键重置恢复默认自适应）。

### 6.5 Pass 8 & Pass 9 子集化回写、色彩保真与三模态导出（FontSubsetter & VectorOverlayWriter）
- **`CIDFontType2` + `Glyph ID` 精准塑形与公式回贴**：Pass 8 使用 `fontTools` 按实际用到的字形子集化目标字体，封装为 PDF `CIDFontType2 (Identity-H)`；Pass 9 将 `uharfbuzz` 输出的 `Glyph ID` 与精确 `x_advance / x_offset` 写入 `TJ` 指令（支持阿语 RTL 连字、重音与标点挤压），遇到 `inline_formula` 光标位则调用 `q ... /Fm_xxx Do Q` 原位矢量贴回；若原样式含非空 `color_cmyk` 且用户未改色，优先输出原生 `DeviceCMYK (k/K)` 保护印刷纯黑（`K=100%`），否则输出 `DeviceRGB (rg/RG)`。
- **`/ToUnicode CMap` 强绑定（防复制乱码）**：子集化嵌入时**强制生成并注入完整的 `/ToUnicode CMap` 映射表**（含连字一对多字符映射），确保成品 PDF 100% 支持划选复制与 `Ctrl+F` 全文搜索。
- **三模态导出与书签/链接映射契约**：
  - `mono`（1:1 单语覆盖）：直接在当前语种生效底板（`clean_base.pdf` 或 `clean_base_{lang}.pdf`）上叠印译文流，写回 `outlines.dst_title` 并原样保留 `/Annots`。
  - `dual_side`（左右双语对照）：新建宽 `2 × CropBox.width`、高 `CropBox.height` 的跨页画布，左半幅挂载 `source_ref.pdf` 对应页 `Form XObject`，右半幅平移 `+CropBox.width` 挂载 `mono` 成品页 `Form XObject`；保持页码索引不变，左/右两侧超链接按平移矩阵同步映射。
  - `dual_alt`（逐页交替双语）：输出 `2N` 页（偶数页 `2i` 为 `source_ref.pdf` 第 `i` 页，奇数页 `2i+1` 为 `mono` 第 `i` 页）；自动将 `outlines` 与页内跳转 `/Annots` 的目标页码重映射至 `2i`（并在译文目录节点指向 `2i+1` 或双语起始页 `2i`）。

---

## 7. 接口契约与本地微调工作台交互规格

### 7.1 CLI 命令行规格（供开发者与批量脚本使用）

```bash
# 基础翻译命令（支持单语种或逗号分隔多语种一次解析派生）
fidelpdf translate input.pdf \
  --src zh --dst en \
  --preset brochure_manual \       # 可选: general | brochure_manual | academic | contract_finance
  --mode mono \                    # 可选: mono | dual_side | dual_alt
  --glossary ./glossary.json \     # 可选: 自定义术语表
  --pages 1-10 \                   # 可选: 仅翻译指定页码范围（其余页默认原样直通保留）
  --slice-only \                   # 可选: 配合 --pages 仅裁剪导出选中页
  --keep-artifacts ./workspace/ \  # 保存 source_ref.pdf / clean_base.pdf / base_ir.json / ir_{lang}.json
  -o output_en.pdf

# 基于工作区持久层毫秒级重压导出（供微调后调用，自动关联 source_ref.pdf 与生效底板）
fidelpdf render --workspace ./workspace/ --lang en --mode mono -o output_fixed.pdf

# 启动本地 Web 双栏微调工作台
fidelpdf serve --port 8000
```

### 7.2 HTTP & SSE API 契约（FastAPI 后端）

| 接口 | 方法 | 职责与核心入参/出参 |
| :--- | :---: | :--- |
| `/api/v1/jobs` | `POST` | 上传 PDF + 参数（`src_lang`, `dst_langs`, `preset`, `glossary`, `pages`, `model_config`），返回 `{ "job_id", "page_count" }` |
| `/api/v1/jobs/{job_id}/events` | `GET (SSE)` | 支持 `?lang={lang}` 实时推送：`stage_changed`、`page_ready`（含该页 `ir` 片段，翻完第 1 页立刻渲染）、`job_completed`、`error` |
| `/api/v1/jobs/{job_id}/source-pdf` | `GET` | 返回 `source_ref.pdf` 二进制流供工作台左栏渲染原版对照视图（页面刷新不丢失） |
| `/api/v1/jobs/{job_id}/base-pdf` | `GET` | 支持 `?lang={lang}`，返回当前语种生效底板（默认共享 `clean_base.pdf`，存在锁定覆盖时返回 `clean_base_{lang}.pdf`） |
| `/api/v1/jobs/{job_id}/ir` | `GET / PATCH` | 支持 `?lang={lang}` 读取/增量更新 `ir_{lang}.json`（带 `ir_revision` 乐观锁，冲突返 HTTP 409；若 `locked` 变更则自动触发单页底板重剥离并返回 `base_pdf_updated: true`） |
| `/api/v1/jobs/{job_id}/blocks/{block_id}/retranslate` | `POST` | 指定 `lang` 对单个区块（或所属 `flow_link` 组）发起局部重译或“更精炼/更正式”润色 |
| `/api/v1/jobs/{job_id}/export` | `POST` | 传入 `lang`、`mode`（`mono` / `dual_side` / `dual_alt`）及可选 `slice_only`，触发 Pass 7~9 重压并返回下载链接 |

### 7.3 本地 Web 双栏微调工作台交互规格（Phase 1 轻量前端）
- **布局**：顶部工具栏（上传文件、目标语种切换、场景预设、模式切换 `对照/微调`、导出按钮）+ 左侧 `source_ref.pdf` 原版视图 + 右侧生效 `clean_base` 叠加可交互 HTML/SVG 译文图层。
- **双栏联动**：滚动同步；鼠标悬停或点击右侧任意译文框（`layout_bbox`），左侧对应原文只读锚点（`src_bbox`）同步浅蓝高亮。
- **核心微调操作**：
  1. **预警直达**：顶部汇总全书预警数（如 `WARN_OVERFLOW` / `WARN_TRANSLATE_FALLBACK`），点击直接定位跳转至标红虚线框；
  2. **PPT 级拖拽**：选中译文框后支持拖拽 8 个控制点调整 `layout_bbox` 宽/高与位置，松手后自动 `PATCH /ir`；
  3. **原地编辑与完美恢复原文**：双击直接编辑文字；悬浮微调条提供 `字号 +/-`、`行距 +/-`、`锁定恢复原文`（触发 `< 30ms` 单页底板重剥离并刷新右栏该页底图）、`AI 单句重译`；
  4. **毫秒级固化导出**：点击导出即可下载所见即所得的高清矢量 PDF（单页重导出 `≤ 200ms`）。

---

## 8. 异常与边界处理矩阵（Edge Cases）

| 异常场景 | 错误码 / 标记 | 预期系统行为 |
| :--- | :--- | :--- |
| 上传非 PDF 或损坏文件 | `ERR_INVALID_PDF` | 接口直接返回 HTTP 400 及明确中文提示，不创建任务 |
| PDF 带打开密码加密 | `ERR_PDF_ENCRYPTED` | 返回 HTTP 422，提示用户先解密或输入密码 |
| PDF 带“禁止复制/编辑”权限锁（无打开密码） | `WARN_PERMISSION_STRIPPED` | `pikepdf` 自动以空密码解密另存 `source_ref.pdf` 并正常处理，记入 `doc_warnings` |
| PDF 含动态 XFA 表单流 | `WARN_XFA_UNSUPPORTED` | 记入 `doc_warnings` 并在前端顶部提示仅处理静态 PDF 页面内容 |
| 超大页数（`> 500 页`） | `chunked_execution = true` | 强制按 20 页/批流式调度回收内存（保留跨批 `flow_link` 尾块前瞻），峰值内存 `≤ 1.5 GB` |
| LLM API 限流（429）或超时 | `WARN_PAGE_TRANSLATE_FAILED` | 单页最多指数退避重试 3 次（2s / 5s / 10s）；仍失败则该页降级保留原文并记入 `page.runtime_warnings`，支持单页重试，不作废已完成页 |
| 目标语种缺失特定生僻字 | 字体 Fallback 链 | 按 `主选 Noto 字体 → 系统通用 CJK/Symbol 兜底字体` 自动回退，严禁输出豆腐块（`□`） |

---

## 9. 核心技术栈与 Phase 1 验收标准（Golden Benchmark）

### 9.1 商业合规技术栈（零 AGPL）
- **后端与引擎**：Python 3.11+、FastAPI、`pypdfium2` (Apache 2.0)、`pikepdf` (MPL 2.0)、`uharfbuzz` (MIT)、`fontTools` (MIT)、Noto / 思源字体 (OFL)。
- **轻量前端工作台**：Next.js (React) + TailwindCSS + `PDF.js` (Apache 2.0)。

### 9.2 量化验收指标（基于 20~30 份本地高难度样本集回归测试）

| 验收维度 | Phase 1 达标红线 | 自动化/人工验收方式 |
| :--- | :--- | :--- |
| **底板无损保真度** | 100% 原生底图、表格线、渐变、矢量图标与免翻公式无损、无重影 | 放大 400% 视觉对比 + 像素差异检测（仅文本区变更） |
| **版面零崩坏率** | ≥ 90% 区块无重叠、无串行、无严重溢出 | 自动化 BBox 碰撞检测脚本 + 样本集人工打分 |
| **型号/金额零篡改率** | ≥ 99.5% 型号、尺寸、单位与财务金额原样保留 | 自动化正则提取前后比对 |
| **导出体积、可检索性与元数据** | 体积 `≤ 原文件 × 1.5`；目录大纲（含译文标题）与超链接 100% 保留；**导出文本 100% 可复制/全文检索零乱码** | 自动化文本重提取校验 + 链接/书签校验脚本 |
| **引擎性能** | 纯本地解析+底板剥离+排版+回写（不含 LLM 耗时）`≤ 0.35 秒/页`；单页微调重导出 `≤ 0.2 秒` | 压测基准脚本 |
