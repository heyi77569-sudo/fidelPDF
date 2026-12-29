# FidelPDF 改动与优化清单（基于基线 `b590872 init`）

> 本文档按模块完整汇总自初始提交（`b590872`）以来全部 **16 个源码/测试文件（+2780/-287 行级别规模演进）** 的根因定位、通用修复与排版优化细节，每项均附代码定位与回归用例依据；按时间顺序梳理的 15 项问题演进列表见 [ISSUE_FIX_TIMELINE.md](./ISSUE_FIX_TIMELINE.md)。

---

## 一、Pass 2 解析与色彩修复（`src/fidelpdf/passes/pass2_parser.py`）

1. **专色与 Pattern 真实颜色保真**
   - **问题**：采用 Separation / DeviceN / Pattern / ICC 色彩空间渲染的文本或表头文字颜色在底流读取失真。
   - **方案**：主轨解析遇非标准 Device 色彩空间时自动标红回落 PDFium `FPDFTextObj_GetFillColor` 真值 RGB（见 `tests/test_milestone1_pillars.py::test_spot_color_preserves_pdfium_rgb_and_records_filled_rect`）。
2. **底图填充色块与梯度条识别（`FilledRect` & `annotate_block_backgrounds`）**
   - **问题**：无边框彩色卡片/反白表头缺少矢量线段时，易与相邻文本混并或排版时下滑偏移。
   - **方案**：在 `_interpret_stream` 收集连续填充色块 `FilledRect`，通过 `annotate_block_backgrounds` 为落于其内的文本块写入 `style.bg_color_rgb`，并与 Pass 7 联动锁定彩色块锚点；同时将着色表格背景框发射为等价 `VectorSegment` 供表格网格检测。

---

## 二、Pass 3 版面重建与视觉融合（`pass3_layout.py` / `pass3_vision_fusion.py`）

1. **统一向量与 OCR 的多栏/表单聚类引擎（`cluster_lines_into_blocks`）**
   - **问题**：扫描/拍照件按行直出时出现两栏错位交叉（comb interleaving，垂直重叠 `vgap < 0` 强行合段）、表单“键值”列粘连错排，以及无线框照片简历左栏向右漂移进证件照。
   - **方案**：抽取共用入口 `cluster_lines_into_blocks`；在 `_should_merge_lines` 增加字号容差（`fs_tol`）、RGB 颜色容差（`color_tol`）、键值冒号分割（`_SPEC_KEY_RE`）与严格同行中心对齐（`row_siblings`）防斜线梳齿交叉；在 `cluster_borderless_table_columns` 固定第 0 列左边界（`span_x0 = cx0`）严防拖入空白边距/头像区。
2. **同行右邻边界锁定与重叠消解（`_resolve_block_overlaps`）**
   - **问题**：同一行左栏段落向外借宽撞向右邻列；上下堆叠块误走左右劈分。
   - **方案**：`_emit_region_blocks` 自动按同排右邻左缘收敛 `layout_bbox` 右界；`_resolve_block_overlaps` 先判定 `is_side_by_side` 再决定水平还是垂直拆分；`_absorb_fragment_blocks` 同步保留 `source_layer`、`ocr_line_bboxes` 与 `bg_color_rgb`。
3. **STIX 学术正文识别与标题/副标题拆分**
   - **方案**：避免将使用 STIX/Symbol 字体的常规英语/科学词汇误当作整块 `inline_formula`；按字号突变与基线跳跃分离主标题与副标题（见 `test_stix_prose_not_inline_math_and_heading_subtitle_separated`）。

---

## 三、Pass 5 底板清理与矢量/注释手术（`src/fidelpdf/passes/pass5_clean_base.py`）

1. **WPS / Word 假粗体（Faux Bold）与透明蒙版轮廓清理（`_find_faux_bold_paint_ops`）**
   - **问题**：办公软件导出 PDF 常以 `Tr=0` 正文叠加一次描边路径或透明 `ca=0` + `12+` 段填充轮廓模拟加粗，Pass 5 仅删字流导致 `clean_base.pdf` 残留黑色/彩色轮廓重影，且空心 Type3 字体色彩丢失。
   - **方案**：扫描 `S/s/f/F/f*` 路径，`ca <= 0.01` 或 `Tr == 3` 叠加 `>= 12` 段路径或匹配字符数的描边轮廓一并置空为 `n`，同步恢复 `style.is_bold = True` 与填充色 `color_rgb`。
2. **内联文本与超链接下划线精准清理（`is_inline_underline_rect` + `_strip_link_underline_annots`）**
   - **问题**：英文原文中的内联下划线（如 `Advisor Registration`）与蓝色超链接下划线（如 `www.mcmcontest.org`）为独立矢量 `re f` / `m l S` 或 `/Link` 注释 `/BS /S /U`；删去原字后下划线留在原坐标，导致中文译文被横线贯穿或底下悬空遗留，且长下划线还误混入 `PageIR.h_dividers`。
   - **方案**：判定位于未锁定原生矢量块内部水平边距与基线下划线纵带内的细水平路径并置空为 `n`；同步过滤 `PageIR.h_dividers`；对 `/Link` 注释清零下划线边宽。**严格豁免保护** `table_grids` 表格框线、段落外通栏分割线及含公式短横线。

---

## 四、视觉 OCR、手写签名保护与光栅底板修复（`vision/ocr_inpaint.py` / `pipeline.py` / `ir/schema.py`）

1. **RapidOCR 参数调优与行框保真（`_get_ocr_engine` / `_quad_line_height`）**
   - **问题**：默认开启 `use_cls=True` 时，模型会将宽幅正立英文行随机误判翻转 `180°` 导致文字撕裂成乱码（如 `sc=0.53`）；默认 `Det.box_thresh=0.5` 会漏检含长省略号或虚线填空的表单行（如 `I/We, ......, hereby declare that:`）。
   - **方案**：全局配置 `Global.use_cls=False`、`Det.box_thresh=0.30`、`Det.thresh=0.20`；新增 `_is_valid_ocr_line` 拦截低置信度单字图标与页面边缘重影碎字符；利用四顶点真实旋转边缘计算行高 `_quad_line_height` 并通过垂直墨迹分位数 `_estimate_ink_height_pt` 校准字号，再经 `_harmonize_ocr_font_sizes` 统一正文主体字号。
2. **手写签名自动识别与锁定保留（`_is_handwritten_signature_line` / `_has_signature_rule_below`）**
   - **方案**：对印刷体高清晰页面（`page_med_sc >= 0.85`）上出现的低置信度短花体行（结合字高膨胀或下方签字横线探测），自动置为 `base_locked=True, locked=True`，在 `clean_base.pdf` 完整保留手写签名原迹与横线。
3. **无涂抹表格保色填充与填空横线桥接（`inpaint_page_image` / `_merge_fill_blank_ocr_lines`）**
   - **问题**：直接大框 TELEA 修复导致表格竖/横线出现灰色涂抹噪斑，且 JPEG 振铃噪点被误判为复杂纹理反色；被 OCR 漏检的短横线把完整一句 `(a)`/`(b)` 割裂并在底图残留贯穿中文的扫描黑线。
   - **方案**：IR 引入 `BlockIR.ocr_line_bboxes` 做逐行精准边界；`_dominant_bg_color` 按 16-bin 量化 RGB 主簇众数识别均匀/微振铃背景（`bg_frac >= 0.30` 时干净实色填充）；`inpaint_page_image` 外 `3px` 边界仅保留 `table_cell` 边框及向盒外延伸的底线，净除段落内联下划线；`_merge_fill_blank_ocr_lines` 扫描基线横线像素将断句和左缩进横线重连为 `______` 完整语义句。
4. **PP-DocLayoutV3 视觉障碍物与内嵌图文字补充（`pipeline.py`）**
   - **方案**：`ocr_inpainted` 页把非文本视觉区（`image`/`chart`/`seal` 等）注入 `PageIR.image_blocks` 作为排版禁区；`native_mixed` 页通过 `extract_embedded_image_prose_blocks` 对海报图/插图内嵌文字 OCR 并由 Pass 5 独立贴片擦除回填。

---

## 五、Pass 6 并发翻译稳定性与多语种校验（`src/fidelpdf/passes/pass6_translator.py`）

1. **防思维链超时、字符预算分批与自动二分拆批（`_build_char_budget_batches` / `run_pass6_translate`）**
   - **问题**：长段落整页打包或默认开启推理模型 `thinking` 时，易触发超时或 JSON 截断，引起单页失败或回退漏翻；固定块数分批会造成过长或拆散上下文。
   - **方案**：`OpenAICompatibleProvider` 默认关闭思考模式（遇 `400` 自动降级）；改为按 **段落原子字符预算（`max_chars=2200, max_blocks=10`）** 并发分批，随批传递前批尾部 `180` 字只读语境（`prev_tail`），遇截断/超时异常自动触发递归二分拆批（`mid = len(batch) // 2`）重发。
2. **多语种数字等价与 OCR 代词误识容错（`validate_translation_detail` / `run_pass6_translate`）**
   - **问题**：OCR 将 `"I am/We are"` 误识为 `"1 am/We are"` 或将 `"Terminal 2"` 译为 `"二号航站楼"` 后，强数字比对找不到阿拉伯数字 `"1"` / `"2"`，导致多次重试仍将整段优质译文回退为英文原文（`WARN_TRANSLATE_FALLBACK`）。
   - **方案**：在 `_normalize_ocr_line_text` 与源数字抽离阶段过滤 `1 am` / `1/We`；目标侧补充中文数词（`一~九百九十九`）、英文数词/序数词与字母粘连编号（`T2` → `2`）解析；两次精准重试后若 `{{KEEP_n}}` 占位符 100% 完整且译文有效，不再因软数字失配整段丢弃回退原文。

---

## 六、Pass 7 自适应排版与多语种重排优化（`src/fidelpdf/passes/pass7_typesetter.py`）

1. **硬锚点保护与照片避障（`_is_hard_anchor` / `_non_bg_images`）**
   - **问题**：表格单元格、带色底纹块以及扫描件印刷框内字段在译文略长时被 `_elastic_push_down` 下推滑出印刷边框；光栅页正文向左/右扩宽会压到人像照。
   - **方案**：`table_cell` 与 `bg_color_rgb` 块划为硬锚点不可移动；`ocr_inpainted` 页禁止整页下推；扩宽与下扩严格检测 `PageIR.image_blocks` 障碍盒（过滤占页 `> 55%` 的整页底图）。
2. **右缘窄栏向左借宽与对齐真伪甄别（`_left_horizontal_clearance`）**
   - **问题**：右侧角色栏（如 `"New Media Operations"`）英文译文比中文长，向右越出页边或被强制折成 3 行，同时传统两端对齐（`justify`）右边缘行易被误标为右对齐。
   - **方案**：右对齐或右侧角色窄框优先向左侧安全空白区域借宽保持单行优雅呈现，并严格限定右对齐检测条件不误伤两端对齐段落。
3. **多语种脚本舒适行距（`_script_leading_candidates`）**
   - **问题**：译文（尤其英文论文译成中文、或德语/阿语混排）若沿用原紧凑行距（`1.05~1.18`）会显得拥挤压迫，而固定 CJK 行距无法覆盖多语言扩展。
   - **方案**：按译文字符占比自动匹配脚本档位（CJK `>= 1.48`、RTL/Indic/SEA `>= 1.52`、Latin `>= 1.32`）优先试排，空间不足再优雅回退；章节标题后强制保留安全底部间距（`_min_bottom_gap`）。
4. **安全垂直向上收紧（`_compact_vertical_flow`）**
   - **问题**：英语原段译成中文后行数减半，原块尾到下一段之间会残留大块空洞，导致“段间空隙比行距还大”。
   - **方案**：在遵守硬锚点、页眉页脚边带（`_is_margin_band`）、同排水平兄弟对齐与 `_has_vertical_barrier`（表格框/`image_blocks`/`h_dividers`）前提下，平滑向上压缩多余垂直空洞；并在 Pass 7 中引入字符预算提示 `_estimate_char_budget`、德语复合词软断点（`soft_break_morpheme`）与 `Tier 4` LLM 长度精炼。

---

## 七、跨平台字体、渲染稳定性与工作台优化

1. **跨平台字体解析补齐（`src/fidelpdf/fonts/resolver.py`）**
   - **方案**：补齐 Windows 常用字体路径（`arial.ttf`、`times.ttf`、`cour.ttf`、`msyh.ttc`、`simsun.ttc`、`simhei.ttf` 等）与 macOS / Linux Noto 字体回退链，消除无字形豆腐块。
2. **PDFium 并发写盘容错（`src/fidelpdf/pdfium_guard.py`）**
   - **方案**：`_render_cache` 原子写盘时捕获 Windows 高并发下瞬时 `PermissionError` 并安全清理临时文件，避免前端并发拉取预览图报错。
3. **Web 双栏微调工作台交互增强（`src/fidelpdf/server/static/index.html`）**
   - **方案**：依据 `style.font_family` 映射衬线/等宽/无衬线字体族与斜体，单行窄框自动垂直居中，当浏览器文字宽度略超盒宽时施加 `0.75~1.0` 横向 `scaleX` 平滑自适应，提升画布与导出成品一致性。
4. **自动化 QA 门禁（`src/fidelpdf/qa_gate.py` & `cli.py`）**
   - **方案**：新增 `fidelpdf qa` 子命令与 `evaluate_rendered_pdf` 量化指标（幽灵字符、框重叠、文字碰撞、右界溢出、字号缩放），支撑 CI 与 Golden 回归验证。

---

## 八、Wave 1（P0/P1 核心缺陷修复）与 Wave 2（Phase 1 PRD 闭环）

1. **核心依赖与边界静默缺陷治理（Wave 1）**
   - **核心依赖补齐（`pyproject.toml`）**：将 `pillow`、`numpy`、`opencv-python-headless` 纳入核心 `dependencies`，消除裸装导入异常。
   - **未映射流操作符审计（`pass3_layout.py` / `errors.py`）**：统计原生文本 `op_index < 0` 字符，记录 `WARN_UNMAPPED_STREAM_OPS`，占比 `>= 30%` 自动锁定防重影叠印。
   - **流水线与分诊加固（`pipeline.py` / `pass0_gatekeeper.py` / `pass1_preflight.py`）**：Pass 7 按页去重消除重复排版；Tier 4 缩句按 CJK (`<8`) / Latin (`<18`) 分流；`/Outlines` 解析异常记录 `WARN_OUTLINE_EXTRACT_FAILED`；`is_scan_by_sparse` 增加 `visible_non_ws < 40` 防误杀。
2. **双语对照 `/Link` 重映射与斜排多行写回（`pass9_writer.py`）**
   - 新增 `_remap_annots` 支持 `dual_side`（右栏 `/Rect` 右移 `+vw`）与 `dual_alt` 内部 `/Dest`、`/GoTo` 目标页索引重写；修复 `abs(blk.rotation) > 1e-3` 多行文本按旋转基线法向推进。
3. **单页重译、术语表接口与活画布工作台升级（`pass6_translator.py` / `pipeline.py` / `server/app.py` / `index.html`）**
   - 后端新增 `retranslate_page_blocks` / `retranslate_page_async`（绕过失败缓存重译整页）及 `POST .../pages/{page_index}/retranslate`、`GET/PUT .../glossary`；前端补齐 9 语种切换、8 控制点拉伸、可展开预警清单直达跳块、「重译此页」与侧边「术语表」抽屉。
4. **视觉宽切分、字体族预算、分批内存回收与矩形裁剪统计（`pass6_translator.py` / `pass5_clean_base.py` / `pass1_preflight.py`）**
   - `flow_link` 按视觉宽（CJK `1.8` / Latin `1.0`）切分且保护 `{{KEEP_n}}`；拉丁字宽细分为 `serif 0.48 / sans 0.52 / mono 0.60`；分批解析即时释放整页 `pil_img` 并在每 20 页 OCR 修图后强制 `gc.collect()`；保守追踪 `re W/W* n` 矩形裁剪统计 `clipped_count`。

---

## 九、Wave 3（CPU 视觉深水区与 G4 Golden QA 基准门禁）

1. **红章 / 公章顶层前景回盖（`vision/ocr_inpaint.py` / `pipeline.py` / `pass5_clean_base.py` / `pass9_writer.py`）**
   - 新增 `extract_red_seal_overlay`（受 `FIDELPDF_RED_SEAL_OVERLAY` 控制）：基于 HSV 红色阈值、环形圆度与内部多独立红斑检验精准提取公章 RGBA PNG 至 `workspace/overlays/p{idx}_seal.png`（排除红字与细长红条），登记入 `PageIR.foreground_overlays`。
   - Pass 5 调用 `erase_red_seal_from_raster` 清除光栅底板残留红印，Pass 9 `_mount_foreground_overlays` 在译文矢量流之后以 RGB + 灰度 `/SMask` Image XObject `/FidelFg{k}` 回盖，实现“红章压住译文”。
2. **手机拍照轻度纠偏与阴影均衡（`vision/ocr_inpaint.py` / `pipeline.py` / `pass5_clean_base.py`）**
   - 新增 `preprocess_photo_image`（受 `FIDELPDF_PHOTO_PREPROCESS` 控制）：干净白底正立扫描件走零改动直通快路径；对存在 `0.7°..12°` 倾角与阴影梯度的拍照件执行仿射纠偏及 LAB 亮度 `L` 通道光照均衡（保持印章/彩色通道饱和度），并由 Pass 3 与 Pass 5 共用保证 100% 像素对齐。
3. **Golden QA 体积比 / 耗时遥测与 6 场景合成门禁（`qa_gate.py` / `cli.py` / `tests/test_golden_benchmark.py`）**
   - `DocQAReport` 新增向后兼容字段 `source_size_bytes`、`output_size_bytes`、`size_ratio`、`parse_seconds`、`parse_sec_per_page`；`fidelpdf qa` 新增 `SizeRatio`、`Parse/p` 列及 `--max-size-ratio`、`--max-parse-sec-per-page` 严格门禁参数，并落地 6 场景 Golden 合成基准测试套件。

---

## 十、Wave 4（Phase 1 全量闭环：行内富文本 `spans`、竖排 CJK 与工作台重构）

1. **行内混排富文本 `BlockIR.spans`（`pass3_layout.py` / `pass6_translator.py` / `pass7_typesetter.py` / `pass9_writer.py` / `index.html`）**
   - Pass 3 `_extract_inline_spans` 对原生多样式块采集 `(is_bold, is_italic, color_rgb)` 子段，单一样式段落严格保持 `spans == []`；Pass 6 使用 `<sN>...</sN>` 与 `|sp` 隔离缓存透传并剥离标签写回干净 `dst_text` 与 `dst_start`/`dst_end`（模型漏标则优雅回退默认样式）；Pass 7 逐段测宽、Pass 9 切换粗斜字体子集与 `rg`/`k` 颜色并同步更新 Web `.dst-text-preview`。
2. **竖排日/韩/繁中版面处理（`pass3_layout.py` / `pass7_typesetter.py` / `pass9_writer.py`）**
   - 受 `FIDELPDF_TRANSLATE_VERTICAL`（默认 `"1"`）控制，Pass 3 解锁 CJK 正文竖排柱并按传统从右向左列序排阅读序（非 CJK 旋转边栏保持锁定）；Pass 7/9 支持目标为 CJK 时正立直排从右向左列写、译为拉丁文时自动 `rotation=90.0` 横排无溢出回写。
3. **左侧 `PDF.js` 渐进矢量渲染与工作台 UI/UX 视觉重构（`server/static/index.html`）**
   - 新增「原稿矢量渲染」开关（`#chkVectorLeft`），渐进加载 Apache-2.0 `PDF.js` 直接渲染 `/source-pdf`（缩放重绘并对齐 `#left-ov-*` 选框），离线/取消时无缝回退 PNG；全面升级为深空点阵工作台设计系统（分组顶栏、美化文件胶囊、居中拖拽上传卡片、3px 进度条与呼吸状态灯、吸顶栏头、页面 `P1/P2` 角标、磨砂抽屉与分段检查器）。

---

## 十一、Wave 5（骑缝章/透视矫正/可插拔 LaMa/生产化任务管理）与多语种同行弹性排版加固

1. **页边半圆骑缝章、四点透视矫正与可插拔 `LaMa` ONNX（`vision/ocr_inpaint.py` / `vision/lama_inpainter.py`）**
   - `_red_seal_mask` 扩展支持贴近左/右页边的半圆形骑缝章提取与顶层 `/SMask` 回盖；`dewarp_photo_quad` 对深色背景梯形纸面拍照件做四点透视矫正（干净扫描件直通）；新增 `lama_inpainter.py` 按 `FIDELPDF_LAMA_ONNX_PATH` 惰性加载 Apache-2.0 ONNX 修复复杂底纹（未配置或异常无缝回退 `TELEA`）。
2. **历史任务列表、F5 刷新恢复、立即粉碎与 24h TTL 自动销毁（`server/app.py` / `index.html`）**
   - 新增 `GET /api/v1/jobs`、`DELETE /api/v1/jobs/{job_id}` 与 `cleanup_expired_workspaces`（`FIDELPDF_WORKSPACE_TTL_HOURS=24` 后台周期清理），前端补齐「历史任务」磨砂抽屉与 `localStorage` 刷新自动恢复。
3. **中法/中西混排字体统一、同行弹性顺移与幻觉 `{{KEEP_n}}` 根治（`pass1` / `pass3` / `pass6` / `pass7` / `pipeline.py`）**
   - **幻觉占位符净除**：`shorten_text_with_llm` 在源文无占位符时显式禁生 `{{KEEP_n}}`，`strip_unknown_keep_tokens` 与 `expand_display_tokens` 全链路剥离源文未定义的孤立 `{{KEEP_n}}`。
   - **混排主体字体统一**：`_build_lines_from_chars` 在 CJK 与西文回退字体（如 `LiberationSerif`）同行混排时优先继承 CJK 主体字体族（`sans`/`serif`），消除列表项字体跳变。
   - **行内小图标避障、同行整行下推与弹性顺移**：`pass1` 将 `>= 8x8pt` 图标/头像纳入 `PageIR.image_blocks` 障碍物（保持 `>= 80pt` 分诊阈值不变）；`_detect_and_expand_right_aligned_columns` 增加紧凑右界与左界众数护栏；`_elastic_push_down` 对同行多字段元素整行同步下移，`_try_nudge_right_row_sibling` 在不跨越图标的前提下将同行右邻角色标签推向右侧空白，避免多语种长标题换行挤压。

---

## 十二、Wave 6：全局字号一致性求解（Global Type Scale Solver）

> 设计规格：[TYPE_SCALE_SOLVER.md](./TYPE_SCALE_SOLVER.md)。本项吸收原清单中的 **D6（表格行字号不齐）**，并与 **D9（压缩兜底）** 打通。

1. **问题：翻译后同角色块字号互不相同**
   - **现象**：同一页正文出现 12 / 10 / 8pt 混排；同一张表格六种字号；序号列被单独压到 4.96pt；同一级标题在第 1 页与第 5 页大小不同。
   - **根因**：Pass 7 是「逐块贪心 + 粗粒度阶梯（0.95/0.92/0.88…）+ 表格行取中位数」，块与块之间没有任何全局约束；且自动扩框后每块都「刚好放得下」，归一化缺少测量基准。
   - **方案**：把字号从「局部试错结果」提升为「全局约束变量」，Pass 7 拆成 **Measure → Solve → Commit → Verify** 四阶段。

2. **新增 `src/fidelpdf/layout/`（`types` / `measure` / `groups` / `solve` / `engine`）**
   - **Measure**：对每块二分求最大可行缩放 `m_b`（12 步，精度 `1e-3`），复用 `_wrap_and_measure` 的 HarfBuzz 真宽，保证「测 = 画」；测量基准为新增的 `BlockIR.intent_bbox`（首次排版前捕获，后续自动扩框不污染）。
   - **Groups**：按「源字号聚类名次 × 排版角色」分组；表格单元格额外做意图判定——整列为数字/编号的走 `passthrough`（`scale=1.0` 原样保留），单列离群（表内同 rank `< 2` 且与列众数差 `> 15%`）提升到表格主体 rank，`FIDELPDF_TABLE_SIZE_POLICY=unify` 时整表统一 rank。
   - **Solve**：组 scale 取组内 `m_b` 的 `q` 分位（默认 `0.9`，`1.0` 表示所有块都放得下），再用 **PAVA 保序回归** 保证「源字号越大，缩放不低于小字号」的层级单调；低于组 scale 的块标记 `escape`（`compress` / `overflow`），保留自身可行字号，**绝不溢出、绝不把整行拖到 4.96pt**。
   - **Commit**：按解出的 scale 重新断行写回 `TypesetResult`，新增 `group_id` / `target_scale` / `escape` 三个可选字段；`pass9_writer.py` 一行不改。

3. **配置与灰度（`config.py`）**
   - `FIDELPDF_LAYOUT_ENGINE=legacy|global`（默认 `legacy`）、`FIDELPDF_FONT_SCALE_SYNC=off|page|doc`、`FIDELPDF_READABLE_FLOOR_RATIO=0.85`、`FIDELPDF_READABLE_FLOOR_PT=9.0`、`FIDELPDF_FONT_SCALE_TOLERANCE=0.10`、`FIDELPDF_FONT_SCALE_QUANTILE=0.9`、`FIDELPDF_TABLE_SIZE_POLICY=preserve|unify` 及三个代价参数。
   - 预览 / 增量编辑 / 压缩循环统一走 `typeset_page_with_layout`；`pipeline.py` 的 Tier 4 压缩候选改读 `escape` 标记（与 D9 打通），压缩后重排重解。

4. **质量门禁与回归（`qa_gate.py` / `tests/test_type_scale_solver.py`）**
   - `DocQAReport` 新增 `scale_groups`、`group_scale_variance`、`escape_compress_blocks`、`escape_overflow_blocks`；组内方差恒为 0 由结构保证。
   - 新增 13 个用例：rank 聚类、分位选择、PAVA 单调、表格 `passthrough` / 离群提升 / `unify`、可读性下限、归一化幂等、`legacy/global` 引擎开关、逃逸压缩后自愈、文档级跨页一致。
   - 全量回归：既有 110 例 + 新增 13 例全部通过。

---

## 十三、Wave 7：CJK 断行禁则、术语强制与上标保留（Q1~Q3）

> 对应 [TRANSLATION_QUALITY_ROADMAP.md](./TRANSLATION_QUALITY_ROADMAP.md) 的 P0 前三项。

1. **Q1 CJK 断行禁则（`pass7_typesetter.py`）**
   - **问题**：CJK 逐字断行，标点可落在行首（`，`、`。`、`）`），开括号可留在行尾（`（`、`「`），中文排版一眼看出是机器生成。
   - **方案**：新增 `_CJK_NO_LINE_START` / `_CJK_NO_LINE_END` 两个禁则集合与 `_apply_kinsoku` / `_apply_kinsoku_str`：断行后把行首禁则字符**回挂**到上一行（悬挂标点），把行尾开括号**下推**到下一行；仅当移动过才重算行宽，拉丁文本零影响。`_wrap_and_measure` 与 `_wrap_spans` 双路径均接入。

2. **Q2 术语表强制校验（`pass6_translator.py` / `errors.py`）**
   - **问题**：glossary 只拼进 prompt，模型可以无视；同词多译无法拦截。
   - **方案**：`validate_translation_detail(..., glossary=...)` 新增输出侧校验——源块命中术语且译文缺失对应译词即判失败，重试提示明确要求「使用文档术语表」；两次重试仍缺失时**软接受**并打 `WARN_TERM_MISS`（避免把源语言原文塞回目标文档）。

3. **Q3 上标 / 脚注标记保留（`pass4_guard.py` / `pass7` / `pass9` / `ir/schema.py`）**
   - **问题**：`_merge_superscript_bands` 只把上标带合并进父行，字号与基线提升信息丢失，译后 `H₂O`、`[1]` 全部变成行内普通数字。
   - **方案**：Pass 4 `_superscript_runs` 按「字号 ≤ 主字号 88% 且基线上移 ≥ 15% 主字号」识别短上标 run，以 `kind="superscript"` 的 `ProtectedToken` 逐字定位替换为 `{{KEEP_n}}`（模型无法移动/翻译）；Pass 7 将其作为原子 token 测宽（`size_ratio` 缩放），Pass 9 按 `size_ratio` 缩小字号、按 `rise_ratio` 上移基线写回。`ProtectedToken` 新增 `size_ratio` / `rise_ratio` 可选字段，向后兼容。

4. **回归与用例（`tests/test_translation_quality_fixes.py`）**
   - 新增 9 例：CJK 禁则行首/行尾、拉丁零回归、术语缺失/命中/大小写/源未命中、Pass 4 上标识别、`{{KEEP_n}}` 原子透传、上标测宽。
   - 全量回归：132 例全部通过。

---

## 十四、Wave 8：回贴链路 D1 / D3 / D9 收口

> 对应 [WRITEBACK_FIX_BACKLOG.md](./WRITEBACK_FIX_BACKLOG.md) 三项遗留待办。

1. **D3 spans 行首定位改用显式偏移（`pass9_writer.py`）**
   - **问题**：按行 `dst_text.find(probe)` 反查行首，重复行/多空格/换行会漂移，粗体与颜色串行。
   - **方案**：`_align_token_offsets` + `_locate_token` 按「跳过连续空白、逐字符匹配」一次性对齐每个 token 的字符偏移（`{{KEEP_n}}` 走精确 `find`），`_split_by_style` 改用该偏移；移除 `dst_cursor` 累加启发式。

2. **D1 基线锚定改用真实 ascender（`fonts/embedder.py` / `pass9_writer.py`）**
   - **问题**：基线写死 `0.85 * fs`，CJK 与拉丁、serif 与 sans 混排时整体偏高/偏低 1~2pt。
   - **方案**：`EmbeddedFontHandle` 暴露子集字体 `ascent_em` / `descent_em`；Pass 9 三个 `valign` 分支与竖排分支统一用 `fs * ascent_em`，handle 缺失时回退 0.85。

3. **D9 压缩提示词与两轮闭环（`pass6_translator.py` / `pipeline.py` / `ir/schema.py`）**
   - **问题**：缩句只给字符数上限，模型不知道框尺寸与术语；压完不复测，经常二次溢出；且不可回滚。
   - **方案**：`shorten_text_with_llm` 新增 `box_w / box_h / font_size / glossary`，prompt 注入「框尺寸 + 术语表 + 不得增删事实/专名」；pipeline 改为「压缩 → 复测 → 收紧 15% 字数再压」两轮闭环；`BlockIR` 新增 `dst_text_origin` / `llm_compressed` 支持对比与回滚。

4. **全局引擎开关验证（`tests/test_writeback_fixes.py`）**
   - 新增 `test_global_engine_sets_group_ids`：`FIDELPDF_LAYOUT_ENGINE=global` 下走 `translate_pdf` 全链路，断言 IR 块带 `group_id` 且成品 PDF 落盘——**确认开关已实现，默认仍为 `legacy`**。
   - 新增 9 例（偏移对齐/空白折叠/span 切段、真实 ascender、基线位置、压缩 prompt、术语违规拒绝、字段往返、全局开关）。
   - 全量回归：**141 例全部通过**。

---

## 十五、Wave 9：Web 工作台全面重做（零构建单文件）

1. **问题**：首屏是居中的大上传卡片，视觉层级混乱、信息密度低；顶栏控件平铺无分组，抽屉与检查器风格不统一。
2. **方案**：
   - **零构建单文件**：设计系统以手写 `<style>` 内联在 `static/index.html` 中，无 Node/npm/Tailwind CLI、无 CDN 运行依赖，离线可用；修改界面即改即生效。
   - **顶栏重做**：品牌标识 + 文件胶囊 + 语言/预设/页码 + 主操作 + 缩放段控件 + 渲染开关 + 预警/历史/术语/导出，4 组之间用 `.tb-sep` 分隔，底部 2px 渐变进度条 + 呼吸状态灯。
   - **移除首屏上传框**：工作区默认呈现左右双栏空态（原稿视图 / 译文活画布占位），只有整窗拖拽时才浮出导入层（`#dropzone.dragover`）；`#pdfFile` 仍保留在顶栏文件胶囊中。
   - **统一设计系统**：深空点阵背景、玻璃拟态抽屉（`backdrop-filter`）、细滚动条、圆角控件、焦点环、悬浮/选中/锁定/告警四态；`<1100px` 单列、`<xl` 隐藏次要控件组。
3. **兼容性**：全部既有 DOM id 与 JS 契约（PDF.js 矢量渲染与 PNG 回退、`spans` 预览、历史抽屉与 `localStorage` 恢复、术语表、inspector 微调）保持不变，仅重写 HTML/CSS 外壳。
4. **回归**：141 例全部通过（含 3 个 HTML 契约用例）。

---

## 十六、Wave 10：外部评审 P0/P1/P2 缺陷修复

1. **Q3 上标误判与基线飞天（P0）**
   - **问题**：`_superscript_runs` 用整个 Block 的基线中位数，多行段落上半部分天然被判为上标；`rise_ratio` 相对段落中线，写回时飞出段落；`_char_positions` 查找失败回退到 0 会错替前文相同字符；旋转块未按文本上方向抬升。
   - **修复**：改为**按行聚类**后相对同行基线与同行主体字号判定，`rise_ratio` 限制在 `0.15~0.70`；`_char_positions` 只做前向匹配、失败即跳过；Pass 9 旋转块按 `(sin_r, -cos_r)` 抬升。

2. **S4 测量盒 / PAVA / 可读下限（P0）**
   - **问题**：曲线测 `intent_bbox` 却用被扩框的 `layout_bbox` 提交；表格单元格 intent 只有单行高度，导致极小 `max_scale` 与假逃逸；PAVA 同 rank 跨 role 互相截断，且下压击穿 `floor_scale`。
   - **修复**：提交阶段复用测量盒；表格单元格测量高度取「intent 与整行高度」的较大者；PAVA 改为**按 rank 取最小值 + 同 rank 角色等量平移**（保留角色差异），floor 作为硬约束最后生效。

3. **D9 压缩闭环（P0）**
   - **问题**：逃逸块用自身已缩小的 `fitted_font_size` 复测，压缩一轮即误判放得下；改写 `dst_text` 后未清空 `spans` 旧偏移。
   - **修复**：新增 `TypesetResult.group_scale`，压缩按组目标字号复测；改写文本时清空所有 span 的 `dst_start/dst_end`，回退默认样式。

4. **D3 / Q1 偏移与禁则残留（P2）**
   - **修复**：行宽测量改用 `line_offsets[ti]`；软断词插入的 `-` 在定位时跳过；`_wrap_spans` 禁则后按真实 atom offset 重测宽；禁则移动后清除空行；从禁则集合移除 ASCII `%` 与重复的 `（`。

5. **Q2 术语校验全链路（P2）**
   - **修复**：缓存命中、`retranslate_block_text`、`retranslate_page_blocks`、`translate_flow` 全部传入 glossary；软接受（`WARN_TERM_MISS`）的译文不再写缓存；拉丁术语改用词边界匹配（`ion` 不再命中 `action`）。

6. **S4 死配置 / 缓存 / 指标（P2）**
   - **修复**：删除未读取的 `readability_lambda / compress_cost / overflow_cost`；`_CURVE_CACHE` 加锁并设 4096 上界，缓存键补 `protected_tokens` / `spans`；`group_scale_variance` 改统计 `target_scale` 而非 `fitted_font_size`。

7. **前端与仓库卫生（P2）**
   - **修复**：核心控件（目标语言、解析、缩放、框线）不再在窄屏隐藏，顶栏改为可换行；**移除 Tailwind/Node 工程，前端保持零构建单文件**；新增 `.gitattributes`（LF 归一）并把 `.run/` 加入 `.gitignore`。
8. **第二轮复审（新引入回归）**
   - **Q1**：禁则恢复 `while nxt`，末行单标点也会回挂（空行由既有清理删除）。
   - **Q2**：`retranslate_page_blocks` 与 `translate_flow` 补 `soft_term_ok`；flow 循环改为「仅 ok 才缓存并 break，软接受作为兜底，三次都未 ok 才采用并打 `WARN_TERM_MISS`」。
   - **S4**：`_enforce_hierarchy` 改回**按 role 的加权 PAVA**（floor 最后生效），既避免同 rank 跨 role 截断，也避免单点连坐；合并单元格仅单段落时放宽到 `cell_h`。
   - **D3**：`_locate_token` 返回 `(start, end)`；遇到软断词插入的 `-` 直接跳过，不再向后搜索真实连字符（`self-check` 场景）。
   - **D9**：`max_chars` 改用组目标字号、`_fits_now` 改用 `intent_bbox`。
   - **P2**：缓存键补 token 负载；上标按行首锚点聚类；术语哈希统一 `_contains_term`；文档计数/环境变量数/窄屏分隔线同步。
   - **回归**：新增 7 例，全量 **161 例通过**。

9. **A/B 基准输出文件名冲突（工具链）**
   - **问题**：`_safe_stem` 把中文文件名清成目录名，`01_tables_reports/成绩证明.pdf` 与 `01_tables_reports/绿茶.pdf` 输出同名，后跑的 PDF 覆盖前者，报告里只剩 5 页的绿茶。
   - **修复**：stem 追加 8 位路径哈希，两份 PDF 产出独立 `*__armA/B.pdf` 与图片；新增 `test_ab_benchmark_stem_is_collision_free`。

---

## 十七、Wave 11：美术品化正文（矢量轮廓文字）的擦除与像素验收

根因分析与逐条证据见 [GHOST_ROOT_CAUSE_OUTLINED_TEXT.md](./GHOST_ROOT_CAUSE_OUTLINED_TEXT.md)。

> 第二轮（外部评审后）更正：第一轮称「命中 8/66 页」是**漏检**，真实为 64/66 页（55 页轮廓藏在 Form XObject）。
> 第二轮补齐 Form 递归检测+空心 Type3/Tr3 信号、重写路径状态机（`n`、`W/W*`、新 `m/re`、只 void 几何、过滤 Image、延后 COW）、
> 字形尺寸门（保住整页色板）、逐块像素门禁 + `gate=fail` 自动回退光栅、`rebuild_single_page_base`/`qa_gate`/`corpus_gate` 接入、
> 前端徽标复位。实测 64 个 native 页 `gate=ok`、`stalled=0`、共擦 116,736/140,157 子路径；测试 231 passed。详见 GHOST_ROOT_CAUSE_OUTLINED_TEXT.md §9。

1. **汉字整段叠在英文上（`outlined_ink.py` 新模块）**
   - **问题**：Figma/Canva/Illustrator 导出件把正文画成**矢量轮廓**（Impact Report 第 3 页 6093 条子路径、仅 8 次填充），
     另配一套**不绘制任何像素**的空心 Type3 文本层（182 个 CharProc 全是 `d1`）。Pass 5 的逐字形 `TJ` 手术
     删掉的正是那层隐形文字，画面英文纹丝不动，Pass 9 把中文压在同一位置。
   - **判定依据**：删光文本算子后渲染 PNG **逐字节不变**；把 8 个 `f` 改成 `n` 后正文全消失。
   - **修复**：新增 `is_outlined_ink_page`（子路径数 ≥120 且 ≥0.8×正文字符）与 `erase_page_ink`：
     按未锁定块 `src_bbox` 挖除轮廓子路径，**在 paint 算子处挖洞而非改序**，保留空路径上的原 paint 算子
     （空路径不绘制，图形状态机不破）；`re` 矩形、裁剪路径、块外图形、锁定块一律保留；
     同一 Form 多处调用时要求每次落点都在块内才擦。
2. **非路径算子不得终结开放路径（漏擦回归）**
   - **问题**：首版把 `rg/scn/gs/BT` 当路径终结符，导出件常在一条复合路径中间换色，导致
     Impact Report 第 15/51 页只擦到 161/1203 与 390/1007 子路径。
   - **修复**：这些算子只透传、不 `close_sub`；仅 `q/Q/cm`（坐标系变化）与 paint 算子切分。
     守住用例 `test_non_path_operator_does_not_end_the_open_path`。
3. **行向量 CTM 复合顺序（嵌套 Form 判定）**
   - **问题**：`ctm.matmul(local)` 与 `outer.matmul(ctm)` 的写法把 Form 内容判到了错误空间，
     嵌套 Form 的轮廓一个都擦不掉（纯平移场景恰好掩盖，故真实页 3 曾看似正常）。
   - **修复**：统一为「先局部后既有 CTM」——`cm` 用 `Matrix(cm).matmul(ctm)`，
     `Do` 记录 `ctm_at_Do.matmul(outer)`，子流再复合 `/Matrix`；
     守住用例 `test_ink_inside_nested_form_is_erased_through_composed_ctm`。
4. **像素级重影验收（`ink_erase_effect`）取代纯文本层口径**
   - **问题**：`qa_gate._count_ghost_chars` 与 `corpus/known_issues.json` 的 `ghost: 4` 只看文本层，
     对本类文档是假绿灯（文本层删干净、画面满页英文）。
   - **修复**：Pass 5 存盘后对每个候选页比较 source/clean_base 的块内栅格，产出
     `changed_ratio`（改动像素占比）与 `residual_ratio`（暗色墨占比）；
     判据取 `changed_ratio < 1%` 记 `gate=fail` + `WARN_OUTLINED_INK_RESIDUAL`——
     因为白字压照片的页面删字后反而**更暗**，暗色墨口径会误判（`residual_ratio=1.14`）。
   - **遥测**：`PageIR.outlined_ink`（`OutlinedInkReport`）随 IR 进 API；右栏页徽标新增绿色 `ink-ok`
     与红色 `P{n} 重影残留`。开关：`FIDELPDF_OUTLINED_ERASE=0` / `FIDELPDF_OUTLINED_GATE=0`。
5. **语料与回归**
   - **实测**：Impact Report 命中 8 页（3、5、6、7、15、27、39、51）全部 `gate=ok`；第 3 页 clean base
     与理想原型逐字节一致（`fe2722dcbb64550c`）；端到端成品第 3 页 ascii 字母 36（专名）、CJK 771、无叠字。
   - **零影响对照**：`alkaline_effluent_graphite_recovery_fenton_en`、`jike_inspection_report_green_tea_*`
     在开关两侧逐页像素相同（未被判定为轮廓页即不进擦除分支）。
   - **回归**：新增 `tests/test_outlined_ink.py` 5 例；全量 **220 例通过**。
