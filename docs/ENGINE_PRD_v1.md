# FidelPDF Core Engine & 微调工作台 — 产品需求文档（PRD v1.1）

> [!NOTE]
> - **文档性质**：Phase 1 **施工级研发与验收 PRD**，供引擎后端、前端工作台与测试直接按规格编码与验收。
> - **上游商业背景**：详见 [REQUIREMENTS_AND_STRATEGY.md](./REQUIREMENTS_AND_STRATEGY.md)。
> - **核心目标**：交付一套**纯 CPU 可运行、零 AGPL 依赖、输出“无字底板 + 可编辑 IR + 高清矢量 PDF”**的核心翻译引擎，并附带**本地 Web 双栏可视化微调调试台**（既是 Phase 1 的高效排错工具，也是未来 SaaS 编辑器的直接雏形）。

---

## 1. Phase 1 范围界定（Scope & Non-Goals）

### 1.1 本期必须交付（In-Scope）
1. **核心 Python 引擎包（`fidelpdf`）**：支持 CLI 命令行调用与 Python SDK / FastAPI 异步调用。
2. **原生 PDF 无损底板剥离**：生成独立持久化产物 `clean_base.pdf`，100% 保留底图、渐变、矢量表格框线、印章图像、目录书签与免翻数学公式。
3. **标准化 IR v1.1**：统一左上角视觉坐标系，支持段落区块、目录书签树（`outlines`）、表格网格（`table_grids`）、前景图层预留位（`foreground_overlays`）与排版预警标记。
4. **防误译云端 LLM 翻译器**：OpenAI 协议兼容（支持 Gemini / DeepSeek / OpenAI / Ollama），含 Two-Pass 术语提取、数字/型号强校验与本地缓存。
5. **弹性排版与矢量回写**：基于 `uharfbuzz` + `fontTools` 子集化嵌入，支持 `mono`（覆盖版）、`dual_side`（左右双语）、`dual_alt`（逐页交替）三种导出。
6. **本地 Web 微调工作台（轻量调试版）**：上传 PDF → 实时 SSE 逐页预览 → 双栏同步高亮 → 鼠标拖拽/改字/调字号微调译文框 → 1 秒重压导出成品 PDF。

### 1.2 本期明确不做（Non-Goals）
- ❌ 不做用户登录、权限、支付充值、点数账本与云端多租户集群；
- ❌ 不做扫描件/漫画 `LaMa` GPU 背景擦除与图片内嵌文字重绘（IR 与路由预留字段，Phase 2 接入）；
- ❌ 不做 Electron/Tauri 桌面端打包与 Word/PPT 非 PDF 格式解析。

---

## 2. 升级版 9 步分诊汇合流水线（核心变更：逐页分流 + 独立底板产物）

为同时应对现实中“电子字与扫描/乱码页混装”的复杂文件，并支持**“一次解析输出多国语言”**与**“网页端微调后 1 秒重压导出”**，流水线在 **Pass 1 按页分诊**，在 **`clean_base.pdf + ir.json` 统一汇合**：

```mermaid
flowchart TD
    A["输入原版 PDF"] --> B{"Pass 1: PreFlightRouter (逐页体检与分诊路由)"}

    B -->|"带打开密码 (encrypted_locked)"| ERR["立即熔断报错 (ERR_PDF_ENCRYPTED)"]

    B -->|"原生电子字页 (native / native_mixed)"| C["Pass 2: StreamAndLayoutParser (PDFium + pikepdf 双轨解剖)"]
    C --> D["Pass 3: BlockAndTableRebuilder (多栏合段 + 表格网格识别)"]
    D --> E["Pass 4: ElementGuard (块级/行内公式分流 + 型号/金额占位)"]
    E --> F["Pass 5: CleanBaseExtractor (剥离旧字指令, 保留底图与块级公式)"]

    B -->|"扫描 / 隐形层 / 转曲 / 乱码页"| V["通道 B: Phase 1 安全旁路原样保留并打预警标签 (Phase 2 接入 OCR + LaMa 像素擦字)"]

    F --> M["中间持久化汇合产物: clean_base.pdf + ir.json"]
    V --> M

    M --> G["Pass 6: ContextTranslator (术语表预扫 + 并发翻译 + 书签翻译 + 数值校验)"]
    G --> H["Pass 7: AdaptiveTypesetter (HarfBuzz 测宽 + 缩字/LLM缩句联动)"]
    EDIT["网页活画布微调 (拖拽框体 / 改字 / 调字号)"] -.->|"跳过 Pass 1~6 (<150ms)"| H
    H --> I["Pass 8: FontSubsetter (CIDFontType2 子集化 + ToUnicode CMap)"]
    I --> J["Pass 9: VectorOverlayWriter (在 clean_base.pdf 上叠印矢量译文与书签)"]
    J --> K["输出: clean_base.pdf + ir.json + 可复制检索成品 PDF"]
```

> **架构设计亮点**：
> - **防毁图保险丝 + 二期立交桥**：Phase 1 遇到混入合同/手册中的扫描页或乱码页自动走“安全旁路”原样保留不瞎印；Phase 2 只需将通道 B 替换为 `OCR + LaMa` 擦除插件，下游 Pass 6~9 与前端画布零改动直接复用。
> - **微调重导出捷径**：当用户在前端画布修改了某个框的位置、字号或译文后，系统**跳过 Pass 1~6**，直接拿修改后的 `ir.json` + 已缓存的 `clean_base.pdf` 执行 **Pass 7 → 8 → 9**，单页重压耗时 < 150ms。

---

## 3. 攻克底层核心难关：`pypdfium2` 与 `pikepdf` 坐标-指令映射方案

直接使用 `pypdfium2` 拿坐标、再拿 `pikepdf` 删内容流会遇到“底层指令无坐标、无明文 Unicode、`TJ` 数组混装保留字符与待翻字符”的工程深坑。Phase 1 规定统一采用**“轻量状态机追踪 + 操作符级安全切分”**方案：

1. **双轨对齐机制**：
   - **主轨（`pikepdf` Content Stream Interpreter）**：递归解析页面内容流及嵌套 `Form XObject`，维护图形状态栈（CTM `cm`、文本矩阵 `Tm/Td/TD/T*`、当前字体 `Tf`、字号与渲染模式 `Tr`），为每一条 `Tj` / `TJ` / `'` / `"` 文本绘制指令生成唯一索引 `op_id = (stream_id, op_index)`，并估算其页面空间锚点与字符序列。
   - **辅轨（`pypdfium2`）**：提取精确的渲染级字符 Unicode、精确像素包围盒（BBox）、RGB 颜色与字体族样式，作为逻辑合段、颜色克隆与阅读顺序的黄金标准。
   - **匹配绑定**：通过顺序对齐 + 空间 IoU 重叠校验，将每个逻辑 `Block` 反向绑定到对应的 `op_id` 列表。
2. **`TJ` 混合数组防误删规则**：
   - 若一条 `TJ` 指令内**全部字符**均属于待翻译文本（未命中免翻公式/保留段），直接移除该绘制操作（保留前置 `Tm/Td` 矩阵变更，不破坏后续文字坐标）。
   - 若一条 `TJ` 指令内**混含免翻公式字符与普通文字**，将整段拆分为待翻译普通文本块与免翻子片段：移除该 `TJ` 后，仅保留免翻子片段（或在 `CleanBase` 中通过 `Tr=3` 隐形模式精准跳过待翻字符并保留免翻字符的原始字形与精确位移），**严禁破坏图形状态栈 `q/Q/cm`**。
3. **跨页共享 `Form XObject` 写时拷贝保护（Copy-on-Write）**：画册与手册常在多页间共用同一个模板 `Form XObject`（如页眉组件、参数框）。当该对象被 `> 1` 个页面引用且仅部分页面参与翻译（如 `--pages` 局部翻译或某页跳过）时，`CleanBaseExtractor` **严禁原地删改共享对象**，必须先深拷贝克隆为当前页私有 `Form XObject` 再剥离文本指令。
4. **绝对保护红线**：`CleanBaseExtractor` 绝不修改或删除任何 `Do`（图像/印章 XObject）、`m/l/c/re/S/f/W`（矢量表格线、裁切路径、背景色块与渐变）指令。

---

## 4. Pass 1 页面体检路由量化阈值（PreFlightRouter）

对每一页独立执行体检，按以下**明确量化阈值**判定 `page_type`：

| 判定类型 (`page_type`) | 量化判定规则（按顺序匹配） | Phase 1 处理行为 |
| :--- | :--- | :--- |
| `encrypted_locked` | PDF 存在打开密码（无法解密） | 立即报错终止，返回错误码 `ERR_PDF_ENCRYPTED` |
| `scan_or_image` | 原生可见字符数 `< 15` 且 页面最大内嵌图片面积占比 `≥ 70%` | 标记需 OCR；Phase 1 跳过翻译原样保留并写入 `warning: "scan_page_skipped"` |
| `invisible_ocr_layer` | 页面存在文本，但 Rendering Mode `Tr == 3`（隐形文字层）字符占比 `≥ 80%` | 丢弃不可靠隐形层，按 `scan_or_image` 标记处理 |
| `outlined_curves` | 原生可见字符数 `< 15` 且 页面短闭合矢量路径数 `≥ 300`（设计师文字转曲） | 标记 `warning: "outlined_text_detected"`，Phase 2 转视觉 OCR |
| `cmap_garbled` | 提取字符中 `U+FFFD`、控制字符（除 `\n\r\t`）或私有区 `U+E000–U+F8FF` 占比 `> 15%` | 触发熔断，标记 `warning: "cmap_garbled"`，防止产出乱码垃圾 |
| `native_mixed` | 满足原生文本条件，且存在宽高均 `≥ 80pt` 的内嵌图片对象 | 原生文字正常翻译；图片记录为 `image_blocks` 供 Phase 2 局部擦除 |
| `native` | 其余正常含矢量字符流的页面 | 全流程原生矢量通道处理 |

---

## 5. 标准化中间文档契约（IR JSON Schema v1.1）

### 5.1 统一几何坐标系强契约（消除前后端偏移与颠倒）
- **基准坐标系**：`ir.json` 中所有页面的 `width`、`height` 与所有元素的 `bbox: [x0, y0, x1, y1]` **统一采用应用页面 `/CropBox`（缺省取 `/MediaBox`）裁剪且按页面 `/Rotate`（0°/90°/180°/270°）视觉摆正后的左上角原点坐标系（单位：`pt`，X 向右递增，Y 向下递增）**。
- **职责边界**：前端 `PDF.js` 与 HTML/SVG 交互层零换算直接按 `[x0, y0, x1, y1]` 绘制；Pass 9 `VectorOverlayWriter` 根据页面记录的原始 `media_box`、`crop_box` 与 `page_rotation` 自动乘以逆仿射变换矩阵写回 PDF 底层流。

### 5.2 IR JSON 数据结构

`ir.json` 是引擎各 Pass、多语种复用与前端微调画布之间的**唯一数据契约**：

```json
{
  "schema_version": "1.1",
  "ir_revision": 1,
  "job_id": "job_20261201_001",
  "doc_meta": {
    "source_pdf": "input.pdf",
    "clean_base_pdf": "clean_base.pdf",
    "source_lang": "zh",
    "target_lang": "en",
    "preset": "brochure_manual",
    "page_count": 24,
    "doc_summary": "XR-900 工业防水设备安装与参数说明",
    "glossary": { "防水等级": "Waterproof Rating" }
  },
  "outlines": [
    {
      "id": "bm_0",
      "src_title": "1. 安全与防水说明",
      "dst_title": "1. Safety & Waterproof Instructions",
      "target_page": 0,
      "children": []
    }
  ],
  "pages": [
    {
      "page_index": 0,
      "width": 595.28,
      "height": 841.89,
      "media_box": [0.0, 0.0, 595.28, 841.89],
      "crop_box": [0.0, 0.0, 595.28, 841.89],
      "page_rotation": 0,
      "page_type": "native_mixed",
      "warnings": [],
      "foreground_overlays": [],
      "image_blocks": [
        { "id": "p0_img1", "bbox": [310.0, 200.0, 540.0, 420.0], "needs_ocr": false }
      ],
      "table_grids": [
        {
          "id": "p0_tbl1",
          "bbox": [50.0, 450.0, 545.0, 720.0],
          "row_count": 6,
          "col_count": 4,
          "uniform_row_font_sync": true
        }
      ],
      "blocks": [
        {
          "id": "p0_b1",
          "source_layer": "vector_text",
          "block_type": "title",
          "table_cell_ref": null,
          "reading_order": 1,
          "bbox": [72.0, 100.5, 520.0, 145.0],
          "rotation": 0.0,
          "stream_op_refs": [{ "stream_id": "main", "op_indices": [14, 15] }],
          "src_text": "XR-900 工业级防水说明书",
          "protected_tokens": {
            "{{KEEP_0}}": { "text": "XR-900", "kind": "model" }
          },
          "dst_text": "XR-900 Industrial Waterproof Manual",
          "style": {
            "font_family": "sans",
            "is_bold": true,
            "is_italic": false,
            "font_size": 22.0,
            "color_rgb": [255, 255, 255],
            "align": "center",
            "line_height": 1.2
          },
          "typeset_result": {
            "fitted_font_size": 20.0,
            "fitted_line_height": 1.15,
            "letter_spacing": 0.0,
            "lines": ["XR-900 Industrial", "Waterproof Manual"],
            "warning": null
          },
          "user_edited": false,
          "custom_font_size": false,
          "locked": false
        }
      ]
    }
  ]
}
```

> **设计预留说明**：
> - `clean_base_pdf`：显式绑定无字干净底板，前端直接渲染它并在其上叠加 `blocks` 交互层。
> - `table_grids`：同一行单元格开启 `uniform_row_font_sync: true`，排版阶段取同行最小缩放字号对齐，避免表格忽大忽小。
> - `foreground_overlays`：Phase 2 扫描件抠出的半透明红章/签名蒙版路径，导出时覆盖于译文之上。

---

## 6. 核心 Pass 量化业务规则

### 6.1 Pass 3 版面分栏、合段与页眉页脚规则
1. **页眉/页脚识别**：位于页面顶部 `8%` 或底部 `8%` 区域，且在 `≥ 3` 页相同 `y` 坐标（误差 `±5pt`）重复出现或仅含页码正则（如 `- 12 -`、`Page 3 of 20`）的文本块，标记为 `header`/`footer`（纯页码默认 `locked: true` 跳过翻译）。
2. **多栏阅读顺序重建**：基于垂直投影直方图（XY-Cut 算法）检测宽度 `≥ 12pt` 的纵向空白沟壑切分多栏；栏内按从上到下排序，栏间按从左到右排序（阿语/希伯来语原文档按从右到左）。
3. **行聚合为段落**：相邻两行同时满足以下条件时合并为同一 `Block`：
   - 水平重叠率 `≥ 60%` 且处于同一栏位/同一表格单元格内；
   - 垂直行距 `≤ 1.6 × 当前字号`；
   - 字体大小差 `≤ 1.5pt`、RGB 颜色欧氏距离 `≤ 25`、且前一行未以明确段落终结且显著短行（行宽 `< 栏宽 × 0.72`）。
4. **断词与跨栏合句**：英文行尾连字符（`-\n`）自动去除拼接；栏尾或页尾未出现句末标点（`. ? ! 。？！：`）且下一栏首行为小写字母或连续中文时，合并送入 LLM 翻译，译后按原两段字数比例回填。

### 6.2 Pass 4 保护与防误译护栏（ElementGuard）
- **数学公式双轨分流（杜绝译后重影）**：识别字体名命中 `CMMI/CMSY/CMEX/MSAM/MSBM/MATH/SYMBOL/STIX/MT2` 或 Unicode 数学符号块带上下标偏移的片段，按位置严格分流：
  1. **独立块级公式（Display Math）**：整块标记 `locked: true`，100% 原样保留于 `clean_base.pdf`，不进入翻译流；
  2. **句内行内公式（Inline Math）**：因跨语种翻译后词序与 X/Y 坐标必然改变，**严禁留在 `clean_base.pdf` 旧坐标造成双影重叠**——必须随所在段落一并从底板剥离，以统一占位符 `{{KEEP_n}}`（`kind: "inline_formula"`，附带原字形/上下标参数或内联矢量片段）嵌入源句，在 Pass 9 随译文流按新词序位置重排回写。
- **商业硬元素保护与统一占位符**：默认正则锁定 `URL`、邮箱、型号/料号（如 `XR-900`、`STM32F407`）、国际认证标识（`CE`/`FCC`/`RoHS`/`ISO 9001`）、纯数字与货币金额（如 `$1,250.50`、`±0.02mm`、`IP68`），支持自定义白名单正则。**所有保护元素统一采用 `{{KEEP_n}}` 命名**（后置解析器自动兼容并归一化大模型偶发插入的内部空格如 `{{ KEEP_0 }}`）。

### 6.3 Pass 6 并发翻译与防幻觉校验（ContextTranslator）
- **Pass 6a（预扫描术语表）**：抽取目录 + 前 3 页高频实体，1 次 LLM 请求生成 20~50 条 `glossary`（与用户手动传入的术语表合并，用户术语表优先级更高）。
- **Pass 6b（按页 Batch 并发翻译）**：每页将 10~20 个 `Block` 打包为严格 JSON 映射 `{ "p0_b1": "..." }` 并发请求，携带 `doc_summary + glossary + 上一段译文`。
- **Pass 6c（目录书签 Outlines 同步翻译）**：提取原 PDF 目录树（`outlines`）标题，携带同一份 `glossary` 批量翻译为 `dst_title`，100% 保持原跳转页码与内部命名锚点不变。
- **后置硬校验与重试**：
  1. 校验返回的 JSON 键集合与请求 100% 一致；
  2. 校验所有 `{{KEEP_n}}` 占位符及源文中的所有**纯数值/小数点/百分比**在译文中零丢失、零篡改；
  3. 任一校验失败自动对失败的单个 Block 触发最多 **2 次** 重试；若 2 次均失败，回退为原文并写入 `warning: "translate_failed_fallback"`，**绝不中断整本任务**。

### 6.4 Pass 7 弹性排版阶梯与溢出兜底（AdaptiveTypesetter）
使用 `uharfbuzz` 计算目标字体真实像素宽，按以下严格阶梯自适应目标 `bbox`：
1. **阶梯 1（压缩行距）**：行距从原值逐步压缩，最低至 `1.05`；
2. **阶梯 2（微缩字间距）**：字间距（Tracking）微缩，最低至 `-0.03em`；
3. **阶梯 3（缩放字号）**：等比缩小字号，下限为 `max(原字号 × 0.65, 6.0pt)`；
4. **阶梯 4（LLM 长度约束缩句）**：若缩放至下限仍溢出 `> 10%`，自动触发 1 次 LLM 精炼重写（Prompt 显式限定目标字符数上限为当前可容纳字数的 `90%`）；
5. **最终兜底**：若精炼后依然无法完全塞入：
   - 若 `bbox` 下方存在连续空白区（无其他 Block 或表格底线），允许自动向下扩展高度最多 `+25%`；
   - 否则保持最小可读字号 `max(原字号 × 0.65, 6.0pt)` 完整输出（**严禁静默截断丢字**），并在 IR 中打上 `warning: "overflow"`，供前端微调画布红色高亮提醒用户手动拉宽框体。
6. **微调重排优先级规则**：当 `user_edited == true` 时，若用户仅拖拽改变 `bbox` 或修改译文（`custom_font_size == false`），Pass 7 重新计算最优断行与缩放字号；若用户手动指定了字号（`custom_font_size == true`），Pass 7 **严格锁定用户指定字号**仅重算断行，绝不自动缩字覆盖用户意图（支持在前端一键重置恢复默认自适应）。

### 6.5 Pass 8 & Pass 9 子集化字体回写与可检索文本保障（FontSubsetter & VectorOverlayWriter）
- **`CIDFontType2` + `Glyph ID` 精准塑形直写**：Pass 8 使用 `fontTools` 按实际用到的字形子集化目标字体，封装为 PDF `CIDFontType2 (Identity-H)` 复合字体；Pass 9 将 `uharfbuzz` 输出的 `Glyph ID` 序列与精确 `x_advance / x_offset` 位移数组写入 `TJ` 指令（天然支持阿语 RTL 连字、欧洲重音符号与中日韩标点挤压）。
- **`/ToUnicode CMap` 强绑定（防复制乱码）**：子集化嵌入时**强制生成并注入完整的 `/ToUnicode CMap` 映射表**（含连字一对多字符映射），确保导出的成品 PDF 不仅视觉高清，且 100% 支持鼠标划选复制与 `Ctrl+F` 全文搜索。
- **目录与超链接写回**：Pass 9 将 `outlines` 中的 `dst_title` 写回 PDF `/Outlines` 字典树，并无损保留页面 `/Annots` 内部/外部超链接矩形框。

---

## 7. 接口契约与本地微调工作台交互规格

### 7.1 CLI 命令行规格（供开发者与批量脚本使用）

```bash
# 基础翻译命令
fidelpdf translate input.pdf \
  --src zh --dst en \
  --preset brochure_manual \       # 可选: general | brochure_manual | academic | contract_finance
  --mode mono \                    # 可选: mono | dual_side | dual_alt
  --glossary ./glossary.json \     # 可选: 自定义术语表
  --pages 1-10 \                   # 可选: 仅翻译指定页码范围
  --keep-artifacts ./workspace/ \  # 保存 clean_base.pdf 与 ir.json
  -o output_en.pdf

# 基于已修改的 IR 与无字底板毫秒级重压导出（供微调后调用）
fidelpdf render --base ./workspace/clean_base.pdf --ir ./workspace/ir.json --mode mono -o output_fixed.pdf

# 启动本地 Web 双栏微调工作台
fidelpdf serve --port 8000
```

### 7.2 HTTP & SSE API 契约（FastAPI 后端）

| 接口 | 方法 | 职责与核心入参/出参 |
| :--- | :---: | :--- |
| `/api/v1/jobs` | `POST` | 上传 PDF + 参数（`src_lang`, `dst_lang`, `preset`, `glossary`, `model_config`），返回 `{ "job_id", "page_count" }` |
| `/api/v1/jobs/{job_id}/events` | `GET (SSE)` | 实时推送任务状态：`stage_changed`、`page_ready`（含该页 `ir` 片段，翻完第 1 页前端立刻渲染）、`job_completed`、`error` |
| `/api/v1/jobs/{job_id}/base-pdf` | `GET` | 返回 `clean_base.pdf` 二进制流供前端 `PDF.js` 渲染底图 |
| `/api/v1/jobs/{job_id}/ir` | `GET / PATCH` | 读取整份 `ir.json`，或带 `ir_revision` 乐观锁增量更新微调后的 `blocks`（坐标、字号、译文、锁定/重置状态；版本冲突返回 HTTP 409） |
| `/api/v1/jobs/{job_id}/blocks/{block_id}/retranslate` | `POST` | 对用户选中的单个区块发起局部重译或指定“更精炼/更正式”风格润色 |
| `/api/v1/jobs/{job_id}/export` | `POST` | 传入 `mode`（`mono` / `dual_side` / `dual_alt`），基于最新 `ir.json` + `clean_base.pdf` 触发 Pass 7~9 重压并返回下载链接 |

### 7.3 本地 Web 双栏微调工作台交互规格（Phase 1 轻量前端）
- **布局**：顶部工具栏（上传文件、语种/场景预设选择、模式切换 `对照/微调`、导出按钮）+ 左侧原版 PDF 视图 + 右侧 `clean_base.pdf` 叠加可交互 HTML/SVG 译文图层。
- **双栏联动**：滚动同步；鼠标悬停或点击右侧任意译文框，左侧对应原文 `bbox` 同步浅蓝高亮。
- **核心微调操作**：
  1. **预警直达**：顶部显示“排版预警数（如 2 处溢出）”，点击直接定位跳转至标红虚线框；
  2. **PPT 级拖拽**：选中译文框后支持拖拽 8 个控制点调整 `bbox` 宽/高与位置，松手后自动 `PATCH /ir`；
  3. **原地编辑与字号调节**：双击直接编辑文字；悬浮微调条提供 `字号 +/-`、`行距 +/-`、`锁定恢复原文`、`AI 单句重译`；
  4. **1 秒固化导出**：点击导出即可下载所见即所得的矢量 PDF。

---

## 8. 异常与边界处理矩阵（Edge Cases）

| 异常场景 | 错误码 / 标记 | 预期系统行为 |
| :--- | :--- | :--- |
| 上传非 PDF 或损坏文件 | `ERR_INVALID_PDF` | 接口直接返回 HTTP 400 及明确中文提示，不创建任务 |
| PDF 带打开密码加密 | `ERR_PDF_ENCRYPTED` | 返回 HTTP 422，提示用户先解密或输入密码 |
| PDF 带“禁止复制/编辑”权限锁（无打开密码） | `WARN_PERMISSION_STRIPPED` | `pikepdf` 自动以只读解密加载并正常处理，记录审计日志 |
| 超大页数（`> 500 页`） | 流式分页调度 | 强制按 20 页为一组分片释放内存，峰值内存控制在 `≤ 1.5 GB` |
| LLM API 限流（429）或超时 | 指数退避重试 | 单页最多重试 3 次（退避 2s / 5s / 10s）；仍失败则该页降级保留原文并标记 `page_failed`，允许用户后续单独重试该页，不作废已完成页面 |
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
