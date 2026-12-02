# FidelPDF 详细架构规格：轻量级 PreFlightRouter 与中间持久层契约（Lean v1.4）

> [!NOTE]
> 本文档为 [ENGINE_PRD_v1.md](./ENGINE_PRD_v1.md) 的施工级下钻规格。遵循**“大道至简、零位图渲染分流、OCR 兜底”**原则，砍除重型图像处理与栅格掩码包袱，纯基于 `pypdfium2 + pikepdf` 现成对象树与几何矩形框完成极速分诊、无损剥离与 IR 持久化。

---

## Part 1：Pass 1 `PreFlightRouter` 极简 4 步页面分类（零位图渲染，`< 2ms/页`）

### 1.1 文档级准入检查（Document Gatekeeper）
1. **格式校验**：无法解析 PDF Header / Cross-Reference 表时，立即抛出 `ERR_INVALID_PDF`（HTTP 400）。
2. **加密三态**：无加密放行；空打开密码仅权限锁（`owner_locked_only`）自动静默解密并记 `WARN_PERMISSION_STRIPPED`；需用户打开密码（`encrypted_locked`）立即熔断返回 `ERR_PDF_ENCRYPTED`（HTTP 422）。
3. **表单与超长分片**：含 `/XFA` 动态表单记 `WARN_XFA_UNSUPPORTED`；`page_count > 500` 开启 `chunked_execution = true`（20 页/批流式释放内存）。

---

### 1.2 页面级 4 步判定流水线
对每一页仅读取 `pypdfium2` 页面对象树（递归展平嵌套 `Form XObject` 并记录绘制序号 `z_index`）与 `pikepdf` 字体字典，**不渲染任何位图**，按以下 4 步直接定性：

#### Step 1：对象属性级“伪可见字 / 隐藏层”过滤
遍历 `FPDF_PAGEOBJ_TEXT`，凡满足以下任一对象属性的文本直接归为**不可见字符**予以剔除：
1. **显式透明/隐形**：`Tr == 3`（保留 `Tr == 7` 裁剪艺术字），或配对透明度为 0（填充 `ca < 0.01` / 描边 `CA < 0.01`）；
2. **零字号与裁剪越界**：经 `Tm × CTM` 合成的有效字号 `< 0.5pt`，或与 `current_clip_bbox ∩ page_crop_box` 的交集面积比 `< 10%`；
3. **关闭图层**：处于文档 `/OCProperties /D /OFF` 默认关闭 `/OCG` 图层内的文本；
4. **上层实心遮挡**：文本 `bbox` 完全压在后续绘制（更大 `z_index`）的不透明大图或不透明填充色块（如白色遮挡矩形，`ca ≥ 0.95` 且无透明 `/Mask`）之下（覆盖率 `IoA ≥ 95%`）。

> 若原始非空字符 `≥ 10` 且上述不可见字符占比 `≥ 80%`（同时页面含大图） → 直接判定为 **`invisible_ocr`（隐藏层扫描页）**，归入 **OCR 兜底通道**。

#### Step 2：空白页与扫描/转曲少字页分流
统计 Step 1 过滤后剩余的真实可见字符（剥除跨 `≥3` 页顶/底 `8%` 同位重复页眉页脚与页码后记为 `body_visible_chars`）：
- **净空白页（`blank_bypass`）**：页面无可见字符、无图片对象、且无有效图形路径 → 原页零开销直通保留，无告警。
- **扫描 / 切片图 / 文字转曲页（`scan_or_curves` → OCR 兜底）**：页面存在图片或图形路径对象，但 **`body_visible_chars < 15`** → 无论其底层是整张扫描图、多条切片图还是设计师文字转曲，无需复杂几何曲线计算，**统一归入 OCR 兜底通道**（Phase 1 安全原样保留并记告警，Phase 2 走 OCR + `LaMa`）。

#### Step 3：字体映射与常用字可读性审计（抓乱码页 `garbled`）
排除已知数学/符号字体（如 `CMMI/CMSY/Symbol/Wingdings/FontAwesome`，转交 Pass 4 处理）及行首孤立单个 Bullet 后，对可见文本执行两级快检：
1. **字体字典可逆性检查**：有非空 `/ToUnicode` → 安全；无 `/ToUnicode` 的简单字体配标准 `WinAnsi/MacRoman/Standard` 或标准 AGL `/Differences` → 安全；公开标准 CJK Ordering 配预定义 CMap → 安全；其余（无映射 `Type3`、自定义编号 `/Differences`、无 CMap 的 `/Identity-H/V`）判为**高风险无映射字体**。
2. **码点与常用字可读率兜底**：统计 `U+FFFD`/控制符/非豁免 PUA，并对文本块校验常用字可读率（如中文块落入《通用规范汉字表》3500 一级常用字比例 `< 65%`、拉丁块元音比异常，拦截 GBK 误作 UTF-16 或错位 `/ToUnicode` 的“合法乱码”）。
- **分级处置**：
  - 若整页异常/高风险字符占比 **`> 20%`** → 整页判定为 **`garbled`（乱码页）**，归入 **OCR 兜底通道**；
  - 若占比 **`≤ 20%`**（仅个别徽标或装饰块异常） → 整页继续走原生通道，仅将该异常块标记 `locked: true` 原样留在底板上。

#### Step 4：`native` 与 `native_mixed` 定级
通过前 3 步的页面均为拥有干净、可读、可安全剥离字符流的原生电子页：
- **`native`（纯原生电子页）**：页面不存在宽高均 `≥ 80pt` 的内嵌位图（注：纯矢量表格框线、彩色字体、半透明文字/矢量水印均天然属于此类，**100% 零 OCR**）。
- **`native_mixed`（图文混合电子页）**：存在宽高均 `≥ 80pt` 的内嵌位图（排除全页低透明度水印图）→ 正文走纯原生矢量通道（零 OCR）；内嵌图片框记录至 `page.image_blocks`（Phase 1 原样保留在底板上，Phase 2 按需仅裁剪该图片框做局部 OCR 检测兜底）。

---

### 1.3 页面分类汇总表

| `page_type` | 核心触发条件 | Phase 1 行为 | Phase 2 演进行为 |
| :--- | :--- | :--- | :--- |
| `blank_bypass` | 无可见字、无图、无有效路径 | 零开销原页直通保留 | 不变 |
| `native` | 可见可读原生字充足、字体安全、无 `≥80pt` 插图 | 全量原生矢量剥离 + 叠印译文（**0 OCR**） | 不变（**0 OCR**） |
| `native_mixed` | 原生字安全可读 + 含 `≥80pt` 内嵌插图（或局部锁块） | 原生字剥离翻译；插图与局部 `locked` 块原样留底板 | 仅对 `image_blocks` 裁剪跑局部 OCR + `LaMa` |
| `invisible_ocr` | 含大图且不可见字符占比 `≥ 80%` | 丢弃隐形层，原页安全保留并记告警 | 整页走 OCR + `LaMa` 兜底 |
| `scan_or_curves` | 有图或路径，但有效正文可见字 `< 15` | 原页安全保留并记告警 | 整页走 OCR + `LaMa` 兜底 |
| `garbled` | 高风险无映射字体或不可读乱码字符占比 `> 20%` | 熔断防输出乱码，原页安全保留并记告警 | 整页走 OCR + `LaMa` 兜底 |

---

## Part 2：双轨解析剥离与轻量中间持久层契约（`clean_base.pdf` + `ir.json`）

### 2.1 Pass 2 ~ Pass 5 核心处理要点（直接用几何矩形 `bbox`，零位图掩码）
1. **对象级双轨锚点绑定（Pass 2）**：
   - 弃用会篡改流顺序的 `TextPage`，递归遍历 `FPDF_PAGEOBJ_TEXT` 与 `pikepdf` 内容流状态机按视觉基线起点 `||P_pike - P_pdfium|| ≤ 0.5pt` 绑定 `op_id = (stream_id, op_index)`。
   - **单条 `TJ` 跨列切片**：数组内出现大负值位移（`< -1200`）时切分记录 `tj_slice`；剥离时**严禁设 `Tr=3` 留隐形旧字**，必须清空被译切片字节并保留位移数值。
   - **伪粗体去重连坐剥离**：原位微偏重复绘制的同文同字号指令合并去重、置 `is_bold = true`，并将全部 `op_indices` 连坐剥离。
2. **基于现成几何矩形 `bbox` 的排版扩框与碰撞检查（Pass 3 & Pass 7）**：
   - **彻底无需栅格位掩码**：直接收集页面现成的几何障碍矩形列表——`image_blocks`（排除低透明度背景水印图）、表格线框 `table_grids.cells`、其他文本块的 `layout_bbox` 以及保留在底板上的 `locked` 块 `src_bbox`。
   - **双框分离**：`src_bbox` 记录原文紧贴框（供左栏对照高亮）；`layout_bbox` 在不与上述几何矩形重叠的前提下向右/向下扩展至栏边界或单元格内框。
   - **引线标注保护（可选轻量规则）**：短标注块若紧贴开放矢量引线端点，标记 `anchor_constraint` 保持连线侧边缘对齐不偏移。
3. **公式双轨分流与共享 `Form XObject` 保护（Pass 4 & Pass 5）**：
   - 独立块级公式标 `locked: true` 留底板；行内公式随句剥离并封装为页面私有微型 `Form XObject`，以 `{{KEEP_n}}` 占位随译文新坐标贴回。
   - 被多页共用的 `Form XObject` 若仅部分页参与剥离，先 Copy-on-Write 深拷贝克隆再改写。

---

### 2.2 工作区文件拓扑与“完美保真恢复原文”
```text
workspace/{job_id}/
├── source_ref.pdf        # 原版只读引用（供左栏对照 & 切换 locked 时单页重提原始流）
├── clean_base.pdf        # 无字矢量底板（剥离所有 locked==false 块后的干净 PDF）
├── base_ir.json          # Pass 1~5 产出的语种无关基准模板（dst_text / typeset_result 为 null）
└── ir_en.json            # 从 base_ir.json 深拷贝派生的目标语种工作文件（前后端唯一契约）
```
- **常规微调（`< 150ms`）**：改词、调字号、拖拽 `layout_bbox` 时，`clean_base.pdf` 不动，直接走 Pass 7~9 重压导出。
- **勾选/取消“锁定恢复原文”（`< 30ms/页`）**：利用持久化的 `stream_op_refs`，仅从 `source_ref.pdf` 重新过滤当前变更单页的内容流替换进 `clean_base.pdf`，100% 还原原版字体、字距与 CMYK 颜色。

---

### 2.3 标准化轻量 `ir.json` Schema（v1.4）

- **统一几何坐标系**：所有 `width/height` 与 `bbox` 均基于应用 `/CropBox` 并按 `/Rotate` 摆正后的**左上角原点坐标系（单位 `pt`，X 向右、Y 向下）**。

```json
{
  "schema_version": "1.4",
  "ir_kind": "derived_translation",
  "ir_revision": 1,
  "job_id": "job_20261202_001",
  "doc_meta": {
    "source_pdf": "source_ref.pdf",
    "clean_base_pdf": "clean_base.pdf",
    "source_lang": "zh",
    "target_lang": "en",
    "preset": "brochure_manual",
    "page_count": 24,
    "doc_summary": "XR-900 工业防水设备安装与参数说明",
    "glossary": { "防水等级": "Waterproof Rating" }
  },
  "outlines": [
    { "id": "bm_0", "src_title": "1. 安全说明", "dst_title": "1. Safety Instructions", "target_page": 0, "children": [] }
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
          "anchor_constraint": null,
          "flow_link": null,
          "reading_order": 1,
          "src_bbox": [56.0, 456.0, 128.0, 474.0],
          "layout_bbox": [56.0, 454.0, 164.0, 481.0],
          "rotation": 0.0,
          "writing_mode": "horizontal",
          "stream_op_refs": [{ "stream_id": "main", "op_indices": [14, 15], "tj_slice": null }],
          "src_text": "工作温度范围 {{KEEP_0}} 至 +85°C",
          "protected_tokens": { "{{KEEP_0}}": { "text": "-40°C", "kind": "measurement", "xobj_id": null } },
          "dst_text": "Operating temp range {{KEEP_0}} to +85°C",
          "style": {
            "original_font_name": "SourceHanSansSC-Bold",
            "font_family": "sans",
            "is_bold": true,
            "is_italic": false,
            "font_size": 10.5,
            "color_rgb": [30, 35, 45],
            "color_cmyk": null,
            "align": "left",
            "valign": "middle",
            "line_height": 1.2
          },
          "typeset_result": {
            "fitted_font_size": 9.5,
            "fitted_line_height": 1.15,
            "letter_spacing": 0.0,
            "lines": ["Operating temp range", "-40°C to +85°C"],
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
