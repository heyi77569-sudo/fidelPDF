# FidelPDF 核心架构与工程设计规范（v1.3 — 唯一事实标准）

> [!IMPORTANT]
> **唯一事实标准（Single Source of Truth）**：本文档精确描述 **FidelPDF 当前代码库已实现的真实架构、数据契约、分诊阈值与工程行为**。早期设计稿（[ENGINE_PRD_v1.md](./ENGINE_PRD_v1.md)、[SPEC_PREFLIGHT_AND_IR.md](./SPEC_PREFLIGHT_AND_IR.md)）中已被代码演进覆盖的细节，**一律以本文档为准**；待完成事项见 [PRD_GAP_AND_ROADMAP.md](./PRD_GAP_AND_ROADMAP.md)。

---

## 1. 系统定位与商业开源合规红线

FidelPDF 是一套**纯 CPU 可运行、零 AGPL 依赖、保留原版面与底图**的交付级 PDF 翻译引擎与本地双栏微调工作台。核心设计目标是在不破坏原文档视觉保真度的前提下，实现“**一次解析，多语种派生**”与“**网页活画布微调 → 毫秒级重压导出可检索矢量 PDF**”。

| 层级 | 采用依赖与协议 | 禁止/隔离边界 |
| :--- | :--- | :--- |
| PDF 解析与流重写 | `pikepdf` (MPL-2.0)、`pypdfium2` (Apache-2.0 / BSD-3) | 严禁 `PyMuPDF` (AGPL) |
| 版面与文字视觉识别 | `rapid-layout` / PP-DocLayoutV3 ONNX、`RapidOCR` (Apache-2.0)、`opencv-python` / `Pillow` | 严禁 `MinerU` / `DocLayout-YOLO` (AGPL) |
| 字形塑形与字体子集 | `uharfbuzz` (MIT)、`fontTools` (MIT)、Noto / 系统 OFL/商业字体 | 强制输出 `/ToUnicode CMap` |
| 服务与 CLI 框架 | `FastAPI` (MIT)、`uvicorn` (BSD-3)、`Pydantic` (MIT)、`Typer` (MIT) | 所有生产依赖限于 MIT/BSD/Apache-2.0/MPL-2.0/OFL |

---

## 2. 全链路四通道流水线架构

实际代码已将早期规划中的视觉扫描/转曲通道升级落地，在 **Pass 1** 按页分诊为 **四条路由通道（Four Routing Channels）**，汇合于语种无关的基准持久层（`source_ref.pdf + clean_base.pdf + base_ir.json`）：

```mermaid
flowchart TD
    IN["输入原版 PDF"] --> P0["Pass 0: Gatekeeper (损坏拦截 / 空密去权限锁 / 提取书签)"]
    P0 --> P1{"Pass 1: PreFlightRouter (逐页 0-7 级短路体检)"}

    P1 -->|"native_vector (native / native_mixed)"| P2["Pass 2: pikepdf 流状态机 + PDFium 字符 & FilledRect 对齐"]
    P2 --> P3["Pass 3: XY-Cut 分栏 + 表格网格 + PP-DocLayoutV3 视觉融合 + 内嵌图 OCR"]
    P3 --> P4["Pass 4: ElementGuard (块/行内公式分流 + KEEP 占位 + 乱码锁块)"]
    P4 --> P5V["Pass 5: -Width TJ 切分 / CoW / 假粗体 & 内联下划线置空 + 数学 XObject"]

    P1 -->|"ocr_inpainted (开启视觉 OCR 的 scan / outlined / invisible / garbled)"| OCR["RapidOCR 识别 + PP-DocLayoutV3 避障 + 填空横线桥接 + 手写签名锁定"]
    OCR --> OCR_P4["Pass 4: KEEP 占位保护"]
    OCR_P4 --> P5R["Pass 5: ocr_line_bboxes 边界保边实色填充 / TELEA 擦字还原光栅底板"]

    P1 -->|"bypass_clean (blank_or_graphic / out_of_range_bypass)"| BC["零改动原页直通"]
    P1 -->|"bypass_visual (关闭 OCR 时的视觉降级页)"| BV["原页直通保留 + 记 WARN_*"]

    P5V --> BASE["语种无关基准层: source_ref.pdf + clean_base.pdf + base_ir.json"]
    P5R --> BASE
    BC --> BASE
    BV --> BASE

    BASE --> P6["Pass 6: 术语预扫 + 字符预算分批并发翻译 + 跨语种数字校验"]
    P6 --> P7["Pass 7: 多语种脚本舒适行距 + 照片避让/借宽 + 弹性重排 + 向上收紧"]
    UI["Web 双栏活画布 (PATCH /ir 改字/调框/锁块增量重剥离)"] -.->|"跳过 Pass 1~6"| P7
    P7 --> P89["Pass 8 & 9: CIDFontType2 子集化 + /ToUnicode + mono/dual_side/dual_alt"]
    P89 --> QA["QA Gate (evaluate_rendered_pdf 零幽灵/零碰撞质量门禁)"]
```

---

## 3. 各 Pass 详细工程设计（Pass 0 ~ Pass 5）

### 3.1 Pass 0（Gatekeeper）与 Pass 1（PreFlightRouter）
- **Pass 0（`pass0_gatekeeper.py`）**：损坏 PDF 抛出 `ERR_INVALID_PDF`（HTTP 400）；非空打开密码抛出 `ERR_PDF_ENCRYPTED`（HTTP 422）；仅权限加密以空密码剥离并记 `WARN_PERMISSION_STRIPPED` 保存 `source_ref.pdf`；检测 `/AcroForm /XFA` 记 `WARN_XFA_UNSUPPORTED`；递归抽取 `/Outlines` 目录书签（`OutlineNode`），目录树提取异常时记录 `WARN_OUTLINE_EXTRACT_FAILED` 而不静默丢失告警。
- **Pass 1（`pass1_preflight.py`）**：严格按 **0 → 7 短路顺序** 判定 `page_type`（`out_of_range_bypass` → `invisible_ocr_layer` → `scan_or_image` → `outlined_curves` → `blank_or_graphic` → `cmap_garbled` → `native_mixed` → `native`）：
  - 当页面命中 `scan_or_image` / `outlined_curves` / `invisible_ocr_layer` / `cmap_garbled` 时，若 `vision_ocr_available()`（即 `FIDELPDF_VISION_OCR != "0"` 且 RapidOCR 可用），`pipeline.py` 将 `route_channel` 升级为 **`ocr_inpainted`**；否则降级为 `bypass_visual` 原页保留并记录告警。`is_scan_by_sparse` 增加 `visible_non_ws < 40` 护栏，防止含小字与配图的章节扉页被误判为扫描件。
  - **矩形裁剪路径与已知高风险字体审计**：通过保守矩形裁剪跟踪（`q`/`Q` + `re W/W* n`，自动跳过曲线路径以免误杀）统计 `clipped_count`；识别无 `/ToUnicode` 的自定义 `/Differences`、未映射 Type3、`/Identity-H` Type0 字体并输出 `suspect_fonts`，支持块级隔离 `WARN_FONT_GARBLED_LOCKED`。

### 3.2 Pass 2（`pass2_parser.py`）双轨流解析
- **坐标统一**：全部坐标统一通过 `/CropBox`（缺省 `/MediaBox`）与 `/Rotate`（0°/90°/180°/270°）映射为**左上角原点视觉坐标系（pt，X 向右，Y 向下）**。
- **主轨 `pikepdf` + 辅轨 `pypdfium2`**：
  - 维护 `GState`（CTM `cm`、字体矩阵、专色/DeviceRGB/CMYK 填充色、文字渲染模式 `Tr`、`ExtGState /ca`）。
  - 提取每条文本操作符确定性引用 `StreamOpRef(stream_id, op_indices, tj_slice)`；针对 Type3 分数宽度与变长 `TJ` 数组精确记录字符推进宽，零 `Tr=3` 幽灵残留。
  - 同步采集 `VectorSegment` 线段及实心 `FilledRect` 矩形（含渐变/色块表头、阴影条，触发 `annotate_block_backgrounds` 为区块注入 `bg_color_rgb` 以识别卡片/反白表头）。
  - 专色（Separation/DeviceN/Pattern）及特殊字符渲染优先读取 PDFium 渲染真值 RGB。

### 3.3 Pass 3（`pass3_layout.py` & `pass3_vision_fusion.py`）版面重建与视觉融合
- **通用聚类引擎（`cluster_lines_into_blocks`）**：同时服务原生矢量文本与 RapidOCR 识别行。支持 XY-Cut 垂直空白沟壑分栏、无边框表格列对齐（`cluster_borderless_table_columns`，保持左栏不侵占空白边距/头像区）、表单键值冒号分离（`_SPEC_KEY_RE`）与严格同行中心对齐防交叉梳齿交错。
- **PP-DocLayoutV3 视觉融合（`vision/layout_detector.py`）**：
  - 原生页面（可选开启 `FIDELPDF_VISION_LAYOUT=1`）对 `formula`/`table`/`figure` 锁定保护并隔离分栏；
  - 扫描光栅页（`ocr_inpainted`）自动将识别到的 `image` / `chart` / `seal` / `header_image` / `footer_image`（`score >= 0.45`）写入 `PageIR.image_blocks`，供 Pass 7 阻止文字压图；
  - `native_mixed` 页面上未覆盖在常规矢量文字下的内嵌图片（如海报图/插图文字）由 `extract_embedded_image_prose_blocks` 额外 OCR 提取并作为 `source_layer="ocr_image"` 区块参与翻译。
- **水平分割线采集、行内富文本与竖排 CJK / 未绑定指令审计（`pass3_layout.py`）**：
  - `PageIR.h_dividers` 仅保留段落外、非内联下划线的宽水平矢量线，作为 Pass 7 纵向收紧硬屏障；
  - `_extract_inline_spans` 对原生矢量块按字符采集 `(is_bold, is_italic, color_rgb)` 子段，仅当存在 `>= 2` 种显著不同样式且偏离主样式段 `1..8` 时写入 `BlockIR.spans`（单一样式块严格保持 `[]` 且 `raw_src_text`/`src_text` 保持纯文本）；
  - `_build_vertical_blocks` 在 `FIDELPDF_TRANSLATE_VERTICAL=1` 时解锁有效竖排 CJK 正文列并按从右向左列序排阅读序，非 CJK 旋转边栏保持锁定；
  - `_build_lines_from_chars` 在 CJK 与西文回退字体（如 `LiberationSerif`）混排时优先以 CJK 主体字体确定 `font_family`；`_detect_and_expand_right_aligned_columns` 严格校验紧凑右界与参差左界避免误伤左对齐列表；
  - 原生矢量区块生成时审计未绑定流操作符字符（`op_index < 0`），命中即记 `WARN_UNMAPPED_STREAM_OPS`，当未绑定非空字符占比 `>= 30%` 时自动设置 `base_locked=True, locked=True` 防止双语重影叠印。

### 3.4 Pass 4（`pass4_guard.py`）与 Pass 5（`pass5_clean_base.py`）
- **Pass 4 保护守卫**：区分块级公式（`display_math` 锁定留白）与句内行内公式（`inline_formula` 随段剥离转私有 `Form XObject`）；正则锁定 URL、邮箱、型号料号（如 `XR-900`）、认证号、工程量值与非数量级货币为 `{{KEEP_n}}`；对含中文数量级（`万/亿/兆`）及普通数词放行交 Pass 6 做跨语种等价校验。
  - **上标 / 脚注标记（Q3）**：`_superscript_runs` **按行聚类**后相对「同行基线 + 同行主体字号」识别短上标 run（字号 ≤ 88%、基线上移 0.15~0.70 em 且夹紧），以 `ProtectedToken(kind="superscript", size_ratio, rise_ratio)` 逐字定位替换为 `{{KEEP_n}}`；旋转块按 `(sin_r, -cos_r)` 抬升，Pass 9 按 `size_ratio` 缩小、`rise_ratio` 上移基线写回。
- **Pass 5 矢量底板手术（`native_vector`）**：
  - 对未锁定区块执行精确 `-Width` `TJ` 切分，跨页共享 `Form XObject` 采用写时拷贝（CoW）隔离；
  - 通过 `_find_faux_bold_paint_ops` 自动置空 (`n`)：WPS/Word 矢量假粗体描边（含 `ca=0` / 多次重绘）、空心 Type3 轮廓字、以及 **`is_inline_underline_rect` 匹配的内联文本/超链接下划线**（严格保留表格框线、段落外通栏分割线、公式横线）；
  - 通过 `_strip_link_underline_annots` 清零与未锁定文本重叠的 `/Link` 注释下划线边宽。
- **Pass 5 光栅底板无痕修复与拍照/红章前景处理（`ocr_inpainted`）**：
  - **手机拍照四点透视矫正、轻度纠偏与光照均衡（`dewarp_photo_quad` + `preprocess_photo_image`）**：Pass 3 与 Pass 5 共用同一确定性纯 CPU OpenCV 预处理入口（确保 OCR 识别框与修图底图 100% 像素对齐）；干净扫描件走零改动快路径直通，带深色外框的梯形纸面拍照件先经四点透视拉正，再对 `0.7°..12°` 倾角或阴影梯度执行仿射纠偏与 LAB 亮度 `L` 通道光照均衡（保留 A/B 色彩通道不洗白红章）。
  - `RapidOCR` 启用 `Global.use_cls=False`（规避正立宽行误翻转 180°）、`Det.box_thresh=0.30, Det.thresh=0.20`（召回含虚线/留白填空行），并做 OCR 字高墨迹校准、正文主体字号归一化与 `_is_handwritten_signature_line` 手写签名自动锁定保留；
  - **全圆公章与页边半印骑缝章前景抠图（`extract_red_seal_overlay` / `erase_red_seal_from_raster`）**：HSV 红色通道 + 全圆环形/贴边半圆弧及内部独立红斑连通域过滤，排除红字与细长红条后将透明底 RGBA 印章落盘至 `workspace/overlays/p{idx}_seal.png` 并记录于 `PageIR.foreground_overlays`，同时在 Pass 5 光栅底板上擦除旧红章，交由 Pass 9 顶层回盖；
  - `_merge_fill_blank_ocr_lines` 扫描基线空白区真实横线像素，将横线两侧或左缩进前的文本片段桥接为完整语义句（插入 `______` 占位）并扩展 `ocr_line_bboxes`；
  - `inpaint_page_image` 按逐行 `ocr_line_bboxes` 做 16-bin 量化主色聚类填充（`bg_frac >= 0.30`，抑制 JPEG 振铃灰斑与反色），复杂纹理底纹（`bg_frac < 0.30`）在配置 `FIDELPDF_LAMA_ONNX_PATH` 时优先调用可插拔 Apache-2.0 `LaMa` ONNX（`lama_inpainter.py`），未配置或异常时无缝回退笔画级 TELEA 修复；外圈 `3px` 边界优先保留表格框线与向盒外延伸的签名底线/分割线，同时净除段落内联填空横线。

---

## 4. 下游翻译、排版、回写与质量门禁（Pass 6 ~ QA Gate）

### 4.1 Pass 6（`pass6_translator.py`）并发翻译与多语种强校验
- **术语预扫（Pass 6a）**：抽取目录与前 3 页高频内容生成 `doc_summary` 与 `glossary`，并与用户自定义术语表合并；同步翻译目录书签 `outlines`（Pass 6c）。
- **段落原子分批 + 滚动上下文（Pass 6b）**：通过 `_build_char_budget_batches(pending, max_chars=2200, max_blocks=10)` 按字符预算构造段落原子批次（绝不从段落中间切断），附带前一批次尾部只读上下文（`180` 字符）保证术语与代词衔接；`_estimate_char_budget` 按字体族区分拉丁字宽系数（`serif 0.48 / sans 0.52 / mono 0.60`）；支持跨栏/跨页 `flow_link` 合句翻译后再按 **视觉宽度权重**（CJK 全角 `1.8` / Latin `1.0`，原子保护 `{{KEEP_n}}`）于词边界安全切分；多样式块自动包裹 `<sN>...</sN>` 标签透传并命中 `|sp` 独立缓存，回写时剥离标签还原纯文本 `dst_text` 并写回 `dst_start`/`dst_end`（模型漏标则平滑回退块默认样式）。
- **二分拆批重试、单页绕缓存重译与失败恢复**：单批遭遇超时/截断异常时自动递归二分拆批（`mid = len(batch) // 2`）重发；若单块校验失败触发最多 2 次精准纠偏重试；`retranslate_page_blocks` 支持绕过磁盘失败缓存并发重译整页。Pass 7 按页去重执行，仅对未逐页排版的页面兜底补排；Tier 4 缩句按脚本区分最小字数阈值（含 CJK `< 8` / 纯拉丁 `< 18`）。
- **跨语种数值等价与软回退护栏（`validate_translation_detail`）**：
  - 强校验源文真实存在的 `{{KEEP_n}}` 占位符完整（支持字面量自动自愈回填），并通过 `strip_unknown_keep_tokens` 与渲染端兜底净除模型幻觉产生的孤立 `{{KEEP_n}}`；
  - 源侧过滤 OCR 常见代词误识（如 `1 am` / `1/We`），目标侧同时解析阿拉伯数字、`万/亿/兆` 与 `thousand/million/billion`、中文数词（`一~九百九十九`）、英文数词/序数词及字母粘连编号（如 `T2` → `2`）；
  - 若 2 次重试后所有 `{{KEEP_n}}` 完整、译文非空且不等于原文，仅存在软数字差异（`missing numeric value`），直接采纳译文而不再粗暴回退英文原文；仅在占位符缺失或请求彻底失败时回退原文并标记 `WARN_TRANSLATE_FALLBACK`。
  - **术语表强制（Q2）**：`validate_translation_detail(..., glossary=...)` 校验「源块命中术语 → 译文必须包含对应译词」，缺失时带术语提示重试；两次仍缺失则软接受并标 `WARN_TERM_MISS`，绝不回退源语言。
  - **压缩兜底（D9）**：`shorten_text_with_llm` 接收 `box_w/box_h/font_size/glossary` 并注入「不得增删事实/专名」护栏；pipeline 按「压缩 → 复测 → 收紧 15% 字数再压」两轮闭环，`BlockIR.dst_text_origin / llm_compressed` 支持对比与回滚。

### 4.2 Pass 7（`pass7_typesetter.py`）多语种自适应排版
- **字形真宽测量**：使用 `uharfbuzz` 结合 `fonts/resolver.py`（跨 Windows / macOS / Linux Noto 字体解析）与系统通用回退链精确测宽，行内公式预留 `bbox_size` 行内盒；对含有效 `spans` 的区块（`_wrap_spans`）逐段切换粗斜字体变体测宽；对未锁定的 `writing_mode == "vertical"` 区块，支持 CJK 直排从右向左堆叠与译为拉丁文时自动 `rotation=90.0` 横排防溢出。
- **空间保护与防挤压规则**：
  - 表格单元格（`table_cell`）及具备 `bg_color_rgb` 的色块卡片在 `ocr_inpainted` 页及表格网格内作为硬锚点（`_is_hard_anchor`），绝不发生位置下滑偏移；
  - 检测 `PageIR.image_blocks`（覆盖 `>= 8x8pt` 行内小图标、证件照及大图）障碍物，阻断水平借宽使译文压盖图标/人像/图表；对同行多字段标题行（`[公司/项目] [岗位] [日期]`）支持 `_try_nudge_right_row_sibling` 向右侧开放留白安全弹性顺移右邻标签，必要时通过 `_left_horizontal_clearance` 对右边缘窄框向左安全借宽；
  - 章节标题底部预留安全留白（`_min_bottom_gap`）；若段落向下溢出进入相邻空白安全区，通过 `_elastic_push_down` 联动下移后续浮动段落（单栏多字段同行元素整行同步下移防错行，在 `ocr_inpainted` 页面禁用下推以严守扫描底图边框）。
- **多语种脚本舒适行距（`_script_leading_candidates`）**：按译文字符占比自动选择紧凑度档位——CJK/全角表意文字默认起始 `max(orig_lh, 1.48)`、RTL（阿语/希伯来语）与 Indic/东南亚复杂脚本 `max(orig_lh, 1.52)`、纯拉丁脚本 `max(orig_lh, 1.32)`；先尝试高可读性行距，仅在空间不足时逐步回落至 `1.05`。
- **CJK 断行禁则（Q1）**：断行后对行首禁则标点（`，。、；：？！）` 等）执行悬挂、对行尾开括号（`（「『` 等）执行下推，仅移动过时重算行宽；拉丁脚本零影响。
- **安全向上收紧（`_compact_vertical_flow`）**：在尊重 `_is_hard_anchor`、栏间距、同行兄弟对齐以及 `_has_vertical_barrier`（表格边框、`image_blocks`、`h_dividers` 水平分割线）的前提下，消除译文缩短后留下的异常大空行。
- **自适应阶梯与微调优先级**：`舒适行距` → `字距微缩 (-0.03em)` → `等比缩字 (下限 max(orig_fs * 0.65, 6.0pt))` → `Tier 4 LLM 长度约束精炼`；手动改字号时 `custom_font_size=True` 严格锁定字号只重排断行，最终兜底标记 `WARN_OVERFLOW` 不丢字。
- **全局字号一致性求解（`layout/`，`FIDELPDF_LAYOUT_ENGINE=global`）**：逐块自适应之后再做一次全局归一——按「源字号聚类名次 × 排版角色」分组，组 scale 取组内最大可行缩放 `m_b` 的高分位（默认 `0.9`），PAVA 保序保证「源字号大 → 缩放不小于小字号」；表格数字列 `passthrough` 原样保留、单列离群提升到表格主体 rank、`FIDELPDF_TABLE_SIZE_POLICY=preserve|unify` 可选。新增 `BlockIR.intent_bbox`（首次排版前的测量基准）与 `TypesetResult.group_id / target_scale / escape`，详见 [TYPE_SCALE_SOLVER.md](./TYPE_SCALE_SOLVER.md)。

### 4.3 Pass 8 & Pass 9（`pass8_subsetter.py` & `pass9_writer.py`）与 QA 门禁
- **Pass 8 & 9**：`fontTools` 按全书实际用到字符集做最小化 `CIDFontType2` 子集并强制生成 `/ToUnicode CMap`（确保成品 100% 可复制/检索）；`pass9_writer.py` 输出按需 `DeviceCMYK`/`DeviceRGB` 矢量流、行内公式 `/Fm_xxx Do` 贴回，支持倾斜块（`abs(blk.rotation) > 1e-3`）多行按旋转基线法向推进、竖排 CJK（`writing_mode="vertical", rotation=0`）逐列从右向左/逐字从上向下写回，以及行内多样式 `spans` 分段切换粗斜字体子集与 `rg`/`k` 颜色；通过 `_mount_foreground_overlays` 在译文矢量流之后以 RGB + 灰度 `/SMask` Image XObject `/FidelFg{k}` 回盖红章；支持 `mono` / `dual_side` / `dual_alt` 三模态导出、目录 `outlines` 写回，以及通过 `_remap_annots` 重映射 `dual_side`（右栏 `/Rect` 右移 `+vw`）与 `dual_alt` 页内 `/Link` 注释及内部 `/Dest`、`/GoTo` 目标页。
  - **D1 基线**：改用子集字体真实 `hhea.ascent`（`EmbeddedFontHandle.ascent_em`），CJK/拉丁/serif/sans 共用同一基线，缺失回退 `0.85em`。
  - **D3 span 偏移**：`_align_token_offsets` 逐 token 计算精确字符偏移（跳过折叠空白、`{{KEEP_n}}` 精确匹配），替代 `dst_text.find(probe)` 启发式，重复行不再串位。
- **自动化质量门禁（`qa_gate.py` & `fidelpdf qa`）**：`evaluate_rendered_pdf` 与 CLI `qa` 量化检查 6 项红线及体积/耗时预算：
  1. `total_ghost_chars == 0`（无双语幽灵残字）
  2. `total_layout_overlaps == 0`（无排版容器框碰撞）
  3. `total_rendered_collisions == 0`（无实渲染字符碰撞）
  4. `total_width_oob == 0`（无超右界溢出）
  5. `total_overflow_blocks` & `total_fallback_blocks` 汇总
  6. `min_font_scale`（最小字号缩放比监控）及 `source_size_bytes` / `output_size_bytes` / `size_ratio` / `parse_seconds` / `parse_sec_per_page`（CLI 支持 `--max-size-ratio` 与 `--max-parse-sec-per-page` 门禁）

---

## 5. 现行 IR Schema v1.2+、持久层与接口契约

### 5.1 核心 Schema 增量字段（`src/fidelpdf/ir/schema.py`）
在 `schema_version = "1.2"` 基础契约上，代码库已定型以下关键字段（与早期稿相比以代码为准）：

| 模型 | 字段名 | 类型 / 枚举值 | 用途与语义约束 |
| :--- | :--- | :--- | :--- |
| `PagePreflight` | `route_channel` | `"native_vector" \| "ocr_inpainted" \| "bypass_clean" \| "bypass_visual"` | 新增 `ocr_inpainted` 承载扫描/转曲/乱码的 CPU 视觉重绘通道 |
| `PageIR` | `h_dividers` | `list[list[float]]` (`[x0, y_mid, x1]`) | 段落外宽水平分割线（`>= 0.18 * page_w`），已过滤内联下划线；Pass 7 纵向收紧屏障 |
| `BlockIR` | `source_layer` | `"vector_text" \| "ocr_image" \| "ocr_outlined"` | 区分原生矢量、图片/扫描 OCR、转曲 OCR 三类来源 |
| `BlockIR` | `block_type` | `"title" \| "paragraph" \| "header" \| "footer" \| "table_cell" \| "caption" \| "display_math" \| "list_item"` | 块级公式严格为 `display_math`，列表项支持 `list_item` |
| `BlockIR` | `ocr_line_bboxes` | `list[list[float]]` | 每行 OCR 精确视觉边框，供 `inpaint_page_image` 逐行精细擦字保边框 |

### 5.2 工作区文件拓扑与并发安全
```text
workspace/{job_id}/
├── upload.pdf / source_ref.pdf   # 只读原稿副本（已去除空打开密码的权限锁）
├── clean_base.pdf                # 共享基准无字底板（矢量删字+清下划线 / OCR 逐行修图）
├── base_ir.json                  # ir_kind="base_template"，语种无关可并发派生多国语言
├── ir_{lang}.json                # 派生语种 IR（含 ir_revision 乐观锁、typeset_result）
├── clean_base_{lang}.pdf         # 切换 block.locked != base_locked 时按需 CoW 生成的单页重剥离底板
├── tx_cache.json                 # LLM 翻译磁盘缓存（key = model|src|dst|preset+budget|g_hash|text）
├── _render_cache/                # PDFium PNG 并发渲染缓存（原子 .tmp + os.replace 写盘）
└── output_{lang}_{mode}.pdf      # 导出成品 PDF
```
- **PDFium 线程锁（`pdfium_guard.py`）**：原生 `pypdfium2` 底层 C 库非线程安全，所有渲染与文本提取经 `PDFIUM_LOCK` 串行化，并发写入 `_render_cache` 捕获 Windows 瞬时 `PermissionError` 容错。

### 5.3 CLI、HTTP/SSE API 与核心环境变量
- **CLI（`fidelpdf.cli:app`）**：`fidelpdf inspect`（Pass 0~1 分诊表）、`fidelpdf translate`（全流程解析翻译导出）、`fidelpdf render`（工作区重压导出）、`fidelpdf serve`（FastAPI 工作台）、`fidelpdf qa`（自动化 QA 质量门禁）。
- **Web API（`fidelpdf.server.app`）**：
  - `GET / POST /api/v1/jobs`（历史任务列表与创建）、`DELETE /api/v1/jobs/{job_id}`（物理粉碎删除工作区，配合 `FIDELPDF_WORKSPACE_TTL_HOURS` 默认 24h 自动定时清理）、`GET /api/v1/jobs/{job_id}/events`（SSE 实时流）
  - `GET /source-pdf`、`GET /base-pdf?lang=`、`GET /pages/{page_index}/image?side=src|base&lang=&scale=`
  - `GET / PATCH /ir?lang=`（带 `ir_revision` 乐观锁，HTTP 409 冲突保护；锁块自动增量重剥离底板）、`POST /blocks/{block_id}/retranslate`、`POST /pages/{page_index}/retranslate`（单页绕缓存重译并清理失败告警）、`GET / PUT /glossary?lang=`（全书术语表读写）
  - Web 前端（`index.html`，零构建单文件：设计系统手写内联）支持多语种下拉（`zh/en/de/ja/ko/fr/es/ru/ar`）、左侧 `PDF.js`（Apache-2.0）渐进矢量渲染与离线 PNG 回退（`#chkVectorLeft`）、整窗拖拽导入（首屏不再展示上传卡片）、3px 实时进度条、8 控制点（四角+四边）拉伸、行内富文本 `spans` 预览、可切换预警清单（点击跳转与按页重译）及侧边术语表抽屉；顶栏按「文件胶囊 / 语言·预设·页码 / 缩放·渲染 / 预警·历史·术语·导出」四组分隔。
  - `POST /export`（`mono | dual_side | dual_alt`，支持 `slice_only`）、`GET /downloads/{filename}`
- **环境变量总表**：

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `FIDELPDF_BASE_URL` / `OPENAI_BASE_URL` | `https://wincode.winning.com.cn/ai/v1` | OpenAI 兼容 LLM 网关地址 |
| `FIDELPDF_API_KEY` / `OPENAI_API_KEY` | `""` | LLM 鉴权密钥（严禁提交入库） |
| `FIDELPDF_MODEL` / `OPENAI_MODEL` | `deepseek-v4.1-flash` | 目标翻译/术语/缩句模型名称 |
| `FIDELPDF_TRUST_ENV` | `"0"` | 是否继承系统 HTTP 代理（`"1"` 启用） |
| `FIDELPDF_LLM_TIMEOUT` | `"90"` | 单次 LLM 请求超时秒数 |
| `FIDELPDF_MAX_CONCURRENCY` | `"8"` | Pass 6 页面/批次最大并发数 |
| `FIDELPDF_DISABLE_THINKING` | `"1"` | 默认关闭思考链加速吞吐（遇 400 自动降级重试） |
| `FIDELPDF_VISION_OCR` | `"1"` | `"0"` 时禁用 RapidOCR（扫描件走 `bypass_visual`） |
| `FIDELPDF_VISION_LAYOUT` | `"1"` | `"0"` 时禁用 PP-DocLayoutV3 视觉版面融合 |
| `FIDELPDF_EMBEDDED_IMAGE_OCR` | `"1"` | `"0"` 时禁用 `native_mixed` 页面内嵌图 OCR 提取 |
| `FIDELPDF_RED_SEAL_OVERLAY` | `"1"` | `"0"` 时禁用 `ocr_inpainted` 页面红章抠图与顶层回盖 |
| `FIDELPDF_PHOTO_PREPROCESS` | `"1"` | `"0"` 时禁用 `ocr_inpainted` 页面拍照纠偏与光照阴影均衡 |
| `FIDELPDF_TRANSLATE_VERTICAL` | `"1"` | `"0"` 时禁用竖排 CJK 正文列自动解锁重排（恢复全锁） |
| `FIDELPDF_PHOTO_DEWARP` | `"1"` | `"0"` 时禁用拍照梯形纸面四点透视矫正 |
| `FIDELPDF_LAMA_ONNX_PATH` | `""` | 本地 Apache-2.0 `LaMa` ONNX 模型路径（未配置回退 TELEA） |
| `FIDELPDF_WORKSPACE_TTL_HOURS` | `"24.0"` | 工作台历史任务自动粉碎保留小时数（`<=0` 关闭） |
