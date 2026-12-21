# FidelPDF 持续修复记录与防冲突红线

> **用途**：长期维护每一次 bug 修复的根因、改动点、回归测试与**不可破坏的不变量**。
> **强制流程**（见 `GEMINI.md`）：修改核心引擎 / 视觉 / 前端代码**前**先核对第一节「高频冲突红线」；修复完成**后**在第二节追加一条 `FIX-NNN` 记录，若引入新约束则同步更新第一节；最后按 `FIX-NNN: <一句话摘要>` 做本地 `git commit`（可用 `git log --oneline --grep="FIX-NNN"` 回溯）。
> 早期（2026-12-07 ~ 2026-12-08）15 项问题见 [ISSUE_FIX_TIMELINE.md](./ISSUE_FIX_TIMELINE.md)。

---

## 一、高频冲突红线（改代码前必查）

1. **`pass9_writer.py`（PDF 写出与内联样式）**
   - 内联加粗/斜体/变色 span 的字形 sample **必须**在 `subset_and_embed_font()` **之前**并入 `texts_by_spec`，否则复用已嵌入的粗体字面会缺字形出 `<0000>` 豆腐块。
   - 默认 `(bold, italic)` 样式直接复用主 `handle`；非默认 span 若含 CJK 块须补 `\u4e2d` 探测字形，避免纯 ASCII 片段解析成无中文的西文字体。
   - `project_spans_to_expanded()` 仅排除 `inline_formula` / `superscript`，**禁止**无条件丢弃所有带 `protected_tokens` 的块。
   - 表格单元格 `line_hz` 下限保持 `>= 55.0%`。

2. **`pass4_guard.py`（占位符打码）**
   - 每次修改 `text`（上标 / 行内公式 / 正则 `{{KEEP_n}}`）**必须**同步调用 `_remap_spans_on_replace` 更新 `blk.spans` 的 `src_start/src_end`；触发过度打码熔断时必须还原 `orig_spans`。
   - `_superscript_runs()` 跳过全大写工程行（字符 `>=8` 且命中 `>35%`）、纯数字/编号小块（防 `1,2,10` 自嵌套）及长度过长/纯字母 run。
   - `_block_chars_from_page()` 须经 `_sort_chars_reading_order()` 按基线+左到右重排；`_char_positions()` 跳过空白并限制前向窗口（`pos+24`），防连字/控制符跳飞后续上标；替换前校验 `text[start:end] == run_txt` 并禁止拆开邮编/数字（如 `400016`、`350017`）。
   - **字体排印样张锁定（`FIX-046`）**：`is_typeface_specimen()` 识别递增字母表串（`AaBbCcDdEe`、`A-Z`、`a-z`）与经典 `Lorem Ipsum` 占位段；Pass 4 直接 `locked=True` 保留原稿字体，Pass 6 `_looks_translatable()` 兜底跳过。

3. **`pass6_translator.py`（翻译、术语表与本地模型）**
   - `_looks_translatable()` **必须**使用 `_NON_LATIN_SCRIPT_RE`（覆盖假名/谚文/西里尔/阿拉伯/泰文等），**不得**退回仅查汉字的 `_CJK_RE`（`_CJK_RE` 仅用于汉字专属检查）。
   - `is_already_target_language()` 对纯目标语块直接透传（仅限非拉丁源→`en` 且纯 ASCII，或非 CJK/非 `ja` 源→`zh` 且含汉字无长拉丁词，禁止误跳过 `fr->en` 或 `ja->zh`）；`validate_translation_detail(..., target_lang=...)` 须拒绝非 CJK 目标语混入 CJK/假名/谚文，防反向翻译污染 TM 缓存。
   - `_sanitize_extracted_glossary()` 双向清洗：非 CJK 目标语言必须丢弃含汉字的译名。
   - `flow_link` 3 次失败必须降级成员块回 `all_pending` 单独重译，禁止静默回显原文。
   - 本地 Qwen3 请求保留 `chat_template_kwargs: {"enable_thinking": False}`（400 时回退剥离）。
   - **核心翻译 6 项契约（`FIX-043`）**：`PROMPT_REV="p10"`；`_build_batch_system_prompt()` 必须保持 `Return ONLY a valid JSON object mapping the EXACT same block IDs.` 之前的 `static_prefix` 逐字节不变（KV-prefix cache），文档级稳定条款（`preset`、`doc_summary`）紧随其后；`_contains_term(term, haystack)` 参数序不可颠倒；`_prescan_glossary()` 跨全书均匀抽样 8 页并提取 `do_not_translate`；`flow_link` 合并翻译透传全局 `<sG>` 并按分片映射回局部 `<sL>`；开启 `on_page_done` 时按页分批并即时 fan-out 触发逐页流式推送。
   - **语义一致性与术语闭环（`FIX-047/048`）**：`_harvest_doc_term_candidates()` 0-Token 扫全书提取缩略词定义、重复 Title-Case 专名与 CJK 2–6 字 n-gram 术语（去子串冗余），`aux_cache` 升级至 `"v3|"`（`replay` 兼容 `"v2|"` 与旧键）；同页批次顺序执行并跨批注入双语 `SRC=... | DST=...` 上文（不同页保持并发），同页无前文时按 `prev_page` 零降速回退取 `p-1` 末段正文（必带 `SRC`，已译/缓存则机会带 `DST`，并拦截字号悬殊或页顶浮注跨页串扰）；Pass 6d（`_reconcile_term_consistency`）先 0-Token 统一短标题/表头/单元格（受 `1.35x/16` 长度保护），无 `WARN_TERM_MISS` 时 0 次 LLM 调用，有预警时最多分 2 批修复 12 块并校验回写 TM。

4. **`pass7_typesetter.py`（自适应排版与表格同步）**
   - `table_cell` 在早期阶段保持 `early_break=False`（先扩宽/窄体/缩写/轻度 `Tz`，禁止过早把 `Grade` 断成 `Gr/ade`）。
   - 同格多块若字号悬殊（`max(orig_fs) / min(orig_fs) > 1.45`）**必须**跳过 `cell_fs` 的 `min` 同步，防止小标签压垮大标题。
   - 行字号同步须同时校验宽度上限 `w_cap` 并重算 `horiz_scale`。
   - 多行 `_fits_height()` 容差收紧为 `max_h * 1.01`；非表格 CJK/假名块留 `0.98` 宽度余量。
   - `_SPAN_STYLE_CACHE` 键必须包含脚本 `(fam, bold, italic, eff_script)`；`_wrap_spans()` 传入块级 `block_script`，并在 `cjk`/`rtl` 缺对应字符时补 `\u4e2d`/`\u0627` 探测，禁止首字符 ASCII 空格缓存西文字体导致中文宽度低估 ~36% 跨栏溢出。
   - `typeset_page()` 对 `abs(abs(rotation)-90)<=1` 走 `_fit_rotated_90_block()`（交换宽高且不改 `layout_bbox`）；`pass9_writer.py` 的 `-90°` 自下而上文本原点取 `(lx0+stack_pad+fs*ascent, ly1)`。
   - `_horizontal_clearance()` 对横向双页跨页画册（`width >= height * 1.25` 且中缝两侧有块、无跨缝正文）禁止左页块越过 `mid - 12pt`；宽正文块（`cur_w >= 140pt`）右扩上限收紧为 `max(cur_w * 1.28, cur_w + 54pt)`，强制折行防横扫空白区。

5. **`pass3_layout.py` & `pass3_vision_fusion.py`（版面与视觉融合）**
   - `_detect_table_grids(..., page_size=...)` 须将超大 `<=2x2` 刀线/包装框降级为 `frame_boxes`，不建 `TableGrid`。
   - `_detect_centered_titles(blocks, page_w)` **必须**同时在 `rebuild_page_blocks()` 和 `cluster_lines_into_blocks()` 调用（否则扫描封面页失效）；同行兄弟判定用 Y 重叠 `> 35%` 而非 `> 2pt`。
   - `_infer_align()` 须保留多行内部居中判定（保护居中序言）。
   - `_merge_superscript_bands()` 须按水平间距切分短簇后逐簇折叠回下方正文行，禁止对整条 `yband` 一刀切拒绝（防止同行多个作者编号/基因型上标变成悬浮幽灵块）。
   - `_build_lines_from_chars()` 行颜色与 `_make_block()` 块颜色须取众数 RGB（禁止取首字符颜色，避免引用开头整行变灰）；`_should_merge_lines()` 遇异色行若同字体/字号/字重/左边缘且共享 `>=2` 字符同色，须允许合并（防长引用链接切碎正文段）。
   - `_VISION_PROSE_LABELS`（`text`/`abstract`/`figure_title`/`table_caption` 等）框内须先调 `merge_same_row_lines(..., max_gap_mult=2.2)` 缝合两端对齐同行碎片（禁止用于 `table` 无框表），并放宽同字号/字重的异色引用与首行缩进两行段尾判定；同时保留段间距、字号跳变、加粗/独立彩色小标题、列表项及段尾短行切分。
   - `rebuild_page_blocks()` 须将超大合并画布格（`colspan>=3` 且 `>=50% W × >=18% H`）降级为 `frame_boxes` 释放至自由排版，并禁止在释放画布框内的行回退 `±2pt` 容差吸附到邻格；`_emit_grid()` 对 `colspan>1` 单元格**禁止**无条件用 `merged_cell and same_baseline` 粘合，须先调 `merge_same_row_lines(..., max_gap_mult=3.0)` 仅缝合近距同字号碎字（如 `检|验`），且 `nxt_y0` 只取水平重叠的后续块。
   - `_make_block()` 在 `cell_multi=True` 时 `ly0` 必须保持 `y0`（严禁因 `cell.bbox[1]` 或顶边距把行向下推压邻行）并保证 `ly1 >= ly0 + max(y1 - y0, 4.0)` 防框反转；`_should_merge_lines()` 遇句末/列表后的 `A. `/`B. ` 须拆分（不误拆句中 `J. Smith`）。
   - `partition_lines_with_vision()` 对 `_FIGURE_LABELS`（`image`）须释放 `>=3` 行且 `n_nws >= 55` 的长句说明框（释放时优先回归匹配语义框，避免撕碎 `text` 段落）；大 `image` 框不得抢占更小语义框（`< 0.60 * fig_area`）的行；`cluster_lines_into_blocks()` 对 OCR 画册页传 `lock_figure_text=(source_layer == "vector_text")`，防止产品图/爆炸图内的标注被整片锁定漏译。
   - **视觉定骨架（`FIX-033`）**：`classify_page_archetype()` 按 `cad_drawing`/`table_form`/`academic_prose`/`brochure_poster`/`general` 隔离版式参数；有视觉结果时必须走 `_detect_tables_with_vision()`——先将矢量线段 `clip_vectors_to_bbox()` 裁进视觉 `table` 框内建表（根除 CAD/包装外框粘连），框外默认归 `frame_boxes`，仅放行 `>=3×3`、无巨型画布格、不撞 `image`/`chart` 区域的真表；视觉正文框内未结束句子的短行续行（小写或 CJK 开头）保持合并。
   - **块 ID 唯一性（`FIX-039`）**：`rebuild_page_blocks()` 末尾（去重、交错合并与竖排块追加之后）必须按序重排全页 `b.id` 与 `b.reading_order`；下游追加块（如 `pipeline.py` 的 `extract_embedded_image_prose_blocks`）必须通过 `_next_block_idx(blocks)` 按已有最大编号 `+1` 起号（禁止盲用 `len(blocks) + 1`），且 `qa_gate.py`/`golden_gate.py` 强制 `duplicate_block_ids == 0` 红线。
   - **独立矢量项目符号（`FIX-042`）**：Pass 5 `_match_vector_list_markers()` 将列对齐或孤立长段的左缘简单矢量圆/方点擦除并提升至 `BlockIR.list_marker`（散点图/CAD 密集邻点 `>=6` 豁免；复杂多路径图标标 `fixed_left_marker=True` 禁止擦除）。Pass 7 对 `fixed_left_marker` / 左缘小图图标以及挂在单行文本项目符号旁的多行段落保持锚定不紧凑上移。Pass 9 在 `_build_page_overlay_bytes()` 按 `layout_bbox` 首行基线（`cy = y0_base - 0.35 * fs`）重新绘制。
   - **跨页 `flow_link` 增强（`FIX-047`）**：`finalize_cross_page_layout()` 忽略单行未标记页边页眉页脚（`h<18pt`），允许跨页桥接悬空标点/介词/连字符断词，禁止跨非相邻页（`nxt_pidx - curr_pidx > 1`）连接，且禁止把 `list_item` / 项目符号编号项拼成前段续句。
   - **跨页续表识别与断格合句（`FIX-049`）**：`_link_cross_page_tables()` 校验连续页、同列数、左右边界 `<=10pt` 与 `colspan==1` 列界 `<=8pt`（中间无正文/标题阻断，放行短「续表/continued」图注）；自动识别重复表头并向 3+ 页传播 `inherited_headers`；无重复表头续页在 Pass 6 `block_roles` 中标注 `table_cell (col: <hdr>)`（不破坏 `static_prefix`）；同列未完结断句建 `FlowLink` 合并翻译。

6. **`ocr_inpaint.py` + `pipeline.py` + `pass5_clean_base.py`（扫描页对齐与无损底板）**
   - `pipeline.py`（OCR 解析）与 `pass5_clean_base.py`（底板擦除）**必须**使用**完全相同**的 `ocr_render_scale(w, h)` 和 `preprocess_photo_image()`，否则框与底图错位。
   - 满幅底图且可见字符稀疏的混合页（`max_image_coverage>=0.85` 且 `visible_non_ws_chars<220`），若全页 OCR 扫出 `>=3` 个未覆盖有意义块，须按同一 `ocr_render_scale` + `preprocess_photo_image` 升级为 `ocr_inpainted`；`extract_embedded_image_prose_blocks()` 仅在用户显式勾选 `translate_images`（`allow_short_titles=True`）时放行短标题/图注，且正立 OCR 弱/竖条占比高时探测 `±90°` 旋转并在正立坐标系去重后反算 `src_bbox`/`rotation`。
   - `pass5_clean_base.py` 的 `_find_text_drop_shadow_image_ops()` 仅移除紧贴未锁 `vector_text` 块且可见像素单色的 `/SMask` 投影图 `Do`（保留彩色图标/插画）；`_apply_embedded_ocr_patches()` 对旋转 `ocr_image` 块按 `ocr_line_bboxes` 紧缩 `0.5pt` 擦除以保护表格线。
   - 平整无倾斜的彩色图文扫描页（`border_std <= 22` 且 `border_spr <= 35` 或 `sat_frac >= 0.12`）**禁止**跑 `_normalized_luma` 去阴影，避免照片过曝偏色。
   - `dewarp_photo_quad()` 须满足至少 2 个角点位于画幅内侧且至少 3 条外边含暗背景（`>=25%`），防止全出血人像/插画页被误裁切并连锁触发去阴影漂白。
   - `inpaint_page_image()` 在 `bg_is_flat`（`std <= 1.5`）或 `stroke_cov >= 0.78` 时保持零模型纯色填充（保护 `test_lama_inpainter_plugin_invocation_and_telea_fallback`）；有渐变/颗粒纸面仅用 `dist > 16` 笔画掩码做局部 TELEA，配合外圈 `3px` 纸色 `ring_med`；收尾须用 `_build_external_rule_preserve_mask()` 还原延伸出框外的细横/竖表格线（不保框内填空下划线）。
   - `_merge_fill_blank_ocr_lines()` 须用 `_rule_continues_under_box()` 拦截横线贯穿文字底部的表格边框，禁止误插 `______` 或跨列合并（如 `CRI`/`2M`/`3M`）。
   - `_estimate_fg_bg_rgb()` 须先筛离群笔画像素（`dist2 >= 400`，不足放宽至 `225`）再取前 50% 中位数，避免细体彩字退化为纯黑。
   - OCR 字号上限保持按页高自适应 `max(72.0, page_h * 0.16)`，禁止写死 `48.0pt`。

7. **`src/fidelpdf/server/static/index.html`（前端画布）**
   - 切换任务/新建任务/清空时必须调 `resetSourceDoc()` 并校验 `jobId` 与 `wrap.isConnected`，防止残留上一篇 PDF 的 P1。
   - `spanRuns()` 须通过 `expandWithSpanMap()` 映射 `{{KEEP_n}}` 偏移；普通段落连续流式渲染不硬插 `\n`，**仅限 `nLines >= 2` 的多行段落**（单行块须保持 `white-space: pre` 防折成两行压住下段），**且必须包进单个 `<div>` 容器**（否则单行块开启 `display:flex; flex-direction:column` 时内联 `<span>`/`<sup>` 会竖向堆叠压住下段）；非段落逐行 `white-space: pre`；无预警块保持 `overflow: visible`。
   - 顶栏 `#chkTranslateImages` 默认不勾选（`translate_images=false`）。
   - 左右同步滚动**必须**绑定在真正滚动容器 `#leftBody`/`#rightBody`（`.pane-body`），禁止绑在 `overflow:hidden` 的 `#leftPane`/`#rightPane`。
   - 右栏默认启用 `#chkTruePdfRight`（`true-pdf-right`，请求 `variant=translated` 单页真实 Pass 9 PDF 渲染 PNG，与导出 `max_diff=0` 像素一致），上层 `.dst-box` 透明作为交互热区；`page_ready`/`job_completed`/`sendPatch`/重译必须调用 `refreshRightPageImage` 无闪烁刷新，同时保留 DOM 文本预览辅助函数作为可切换回退模式。
   - **纯净阅读态（`FIX-034`）**：`.src-box`/`.dst-box` 默认全透明无框（勾选「显示框线」或悬停/选中时高亮）；`.handle` 默认 `display:none` 且仅在 `selectedBlock && !b.locked` 时懒挂载（`7px` 小圆点，极矮/窄块自动隐藏中点手柄）；支持点空白处或按 `Esc` 收起。
   - **左栏默认 PDFium 与 PDF.js CMap（`FIX-041`）**：`#chkVectorLeft`（「原稿矢量渲染」）默认不勾选（左栏与右栏统一走后端 PDFium 渲染，防止无 `/ToUnicode` 的 `Adobe-GB1` 等东亚 CID 字体在左栏静默丢字）；手动勾选时 `pdfjsLib.getDocument` 必须携带 `cMapUrl`、`cMapPacked = true`、`standardFontDataUrl`。
   - **Apple Mac 官网浅色视觉系统（`FIX-045`）**：主色变量统一为 `--bg: #f5f5f7`、`--surface: #ffffff`、`--elevated: #e8e8ed`、`--brand: #0071e3`、`border-radius: 980px` 胶囊按钮与 `backdrop-filter: saturate(180%) blur(20px)` 毛玻璃顶栏；4 个视图复选框（`#chkTruePdfRight`/`#chkBoxes`/`#chkTranslateImages`/`#chkVectorLeft`）收拢至 `.tb-status` 右侧 `.tb-toggles` 保持主导航栏极简，保留全部 DOM ID 与交互契约（含 `.handle` 的 `border-radius: 50%` 空格）。
   - **页码角标位置（`FIX-046`）**：`.page-wrap` 使用 `margin:26px auto 18px; overflow:visible`（圆角裁切下沉至 `.page-img`/`.page-canvas`），`.page-badge` 置于卡片外上方（`top:-23px; left:2px`），避免压住幻灯片左上角标题。

8. **测试与 `.env` 隔离**
   - 任何断言 mock LLM 调用次数的单测，必须 `monkeypatch.delenv("FIDELPDF_TM_PATH", raising=False)` 并隔离 `load_dotenv_file`，防止本地 `.env` 的 `corpus/_cache/tm.sqlite` 命中缓存掩盖调用断言。
   - **全局 TM 隔离与三态门禁（`FIX-044`）**：`tests/conftest.py` 通过 `autouse` fixture 默认设 `FIDELPDF_TM_PATH=off`（禁止污染本地 `tm.sqlite`）；`shorten_text_with_llm()` 必须经 `_is_over_abbreviated()` 拦截晦涩点截断（如 `Безопасн.`）与相对原文的过度截断；`retranslate_block_text()`/`retranslate_page_blocks()` 统一校验重试与干净译文回写 TM；`qa_gate.py` 将 `total_wrong_script_blocks==0` 纳入硬红线并输出 `verdict`（`deliverable`/`needs_review`/`failed`）与 `review_blocks`；Pass 6 对 `mock_provider` 豁免异脚本拦截（保 `[译]` 离线回归），并在收尾同步书签与正文标题、翻译并由 Pass 9 写出 `/Info`（`Title`/`Subject`/`Keywords`）。

---

## 二、持续修复台账（2026-12-19 起）

| ID | 日期 | 问题现象 / 样例 | 根因 | 修改文件 | 防冲突要点 | 回归测试 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `FIX-001` | 12-19 | 换第二篇文档时左栏仍显示上一篇 P1 | PDF.js 实例未销毁且缺 `jobId` 并发守卫 | `index.html` | 切/建/清任务必调 `resetSourceDoc()` | `test_e2e_render_and_api.py` |
| `FIX-002` | 12-19 | 内联 span 中文成 `<0000>` 豆腐块 | 纯 ASCII span 重解析出西文字体 | `pass9_writer.py`, `qa_gate.py`, `cli.py`, `corpus_gate.py` | 默认样式复用主 `handle`；非默认补 `\u4e2d` 探测 | `test_reported_bug_fixes.py` |
| `FIX-003` | 12-19 | 跨段 `flow_link` 静默漏译回原文 | 3 次失败后未降级单块重译 | `pass6_translator.py` | 失败成员必须回落 `all_pending` | `test_reported_bug_fixes.py` |
| `FIX-004` | 12-19 | 全大写工程标注误判上标并过度打码 | `_superscript_runs` 误收工程大写行 | `pass4_guard.py` | 保留大写行豁免与 `>=4` token 熔断 | `test_reported_bug_fixes.py` |
| `FIX-005` | 12-20 | 极窄表格中译英穿格或词中折断（`Gr/ade`） | 固定大 padding、早期断词、行同步不查宽 | `pass3_layout.py`, `pass7_typesetter.py`, `pass9_writer.py`, `resolver.py`, `qa_gate.py`, `index.html`, `pipeline.py` | `table_cell` 保持 `early_break=False`；`Tz>=55%`；保留主动缩写去重 | `test_narrow_table_opt.py` |
| `FIX-006` | 12-20 | 本地 Qwen3-8B 慢且长段截断 | 默认开 thinking 且 `max-tokens=512` | `pass6_translator.py`, `scripts/dev_local.sh`, `scripts/dev_cloud.sh` | 保留 `enable_thinking: False` 与 `--max-tokens 4096` | 本地实测 `0.97s` |
| `FIX-007` | 12-20 | 中译英表头仍夹带中文术语 | 术语表清洗仅防 `en->zh` 未防反向污染 | `pass6_translator.py` | 非 CJK 目标禁入含汉字译名 | `test_reported_bug_fixes.py` |
| `FIX-008` | 12-20 | 日文纯假名短语漏译（Hello Kitty P4） | `_looks_translatable` 仅检查 `_CJK_RE` | `pass6_translator.py` | 使用 `_NON_LATIN_SCRIPT_RE`，勿退回 `_CJK_RE` | `test_visual_and_script_fixes.py` |
| `FIX-009` | 12-20 | 含 `{{KEEP_n}}` 的加粗/变色导出丢失（Ostrelle） | Pass 9 遇 `protected_tokens` 弃 span 且子集在后 | `pass4_guard.py`, `pass7_typesetter.py`, `pass9_writer.py`, `index.html` | Pass 4 必重映射 span；Pass 9 须在嵌入前收集字形 | `test_visual_and_script_fixes.py` |
| `FIX-010` | 12-20 | 包装大框压垮 `28pt` 标题至 `6.64pt`（Ostrelle） | 刀线框误建 `2x2` 表且格内 `min` 同步 | `pass3_layout.py`, `pass7_typesetter.py` | 超大 `<=2x2` 降为 `frame_boxes`；字号比 `>1.45` 跳过同步 | `test_visual_and_script_fixes.py` |
| `FIX-011` | 12-20 | 封面/页眉/居中序言偏左（Everdell / Kitty） | 缺页级居中、OCR 未调用、无多行居中判定 | `pass3_layout.py` | 两条聚类入口都要调 `_detect_centered_titles` | `test_visual_and_script_fixes.py`, `test_scan_fidelity_fixes.py` |
| `FIX-012` | 12-20 | 段落前端孤字折行、诗歌底行被裁（Everdell P2） | 硬插 `\n` + 高度容差 `1.05` + `overflow:hidden` | `pass7_typesetter.py`, `index.html` | 容差 `1.01`、CJK `0.98`、段落连续流式渲染 | `test_visual_and_script_fixes.py` |
| `FIX-013` | 12-20 | 橙色说明框误锁未译（Everdell P9） | 小字号长句被 `_FIGURE_LABELS` 锁死 | `pass3_vision_fusion.py` | `>=3` 行且 `n_nws>=55` 必须释放 | `test_visual_and_script_fixes.py` |
| `FIX-014` | 12-20 | Web UI 缺少图片内文字翻译开关 | `FIDELPDF_EMBEDDED_IMAGE_OCR` 未透传 API/UI | `pipeline.py`, `app.py`, `index.html` | `#chkTranslateImages` 默认 `false` | `test_visual_and_script_fixes.py` |
| `FIX-015` | 12-20 | 67p 彩图扫描页过曝偏色 & 放大至 34MP | 4×4 方差把照片误判阴影；固定 `scale=2.0` | `ocr_inpaint.py`, `pipeline.py`, `pass5_clean_base.py` | 两处必须共享 `ocr_render_scale`；彩页禁提亮 | `test_scan_fidelity_fixes.py` |
| `FIX-016` | 12-20 | 扫描标题卡死 `48pt`、彩字变黑、擦除有白块/色差 | 硬编码上限、85 分位采到背景、纯色整块覆盖 | `ocr_inpaint.py` | `max_fs` 按页高；离群笔画采样；`bg_is_flat` 保纯色快路径 | `test_scan_fidelity_fixes.py`, `test_milestone3_ocr_inpaint.py` |
| `FIX-017` | 12-20 | 前端拖动滚动条无法左右对照同步滑动 | 改版后 `onscroll` 仍绑在 `overflow:hidden` 的 `#leftPane`/`#rightPane`，真正滚动容器是 `#leftBody`/`#rightBody` | `index.html` | 左右同步滚动必须绑在 `#leftBody`/`#rightBody` 并用 `requestAnimationFrame` 防回弹 | `test_index_html_binds_scroll_sync_to_pane_bodies` |
| `FIX-018` | 12-20 | 扫描书 P22 人像照片仍过曝偏色且裁切（`job_b17de53e6b`） | 右侧书脊暗边使 `dewarp_photo_quad` 误判梯形，设 `did_dewarp=True` 后跳过保护并触发 `_normalized_luma` 漂白 | `ocr_inpaint.py` | 透视矫正须有内侧角点（`>=2`）与三边暗背景（`>=25%`）；平整无倾斜去阴影阈值 `border_std>22` 或 `border_spr>35` | `test_dewarp_skips_full_bleed_portrait_with_one_dark_edge` |
| `FIX-019` | 12-20 | 学术论文作者编号悬空撞字、邮编错抬、`Ctsk^{Spp1}/Spp1^{f/f}` 与 `0.5%^{47}` 错位（*Cancer Cell* `job_3597bae4d2`） | `_merge_superscript_bands` 整行拒绝多上标带；Pass 4 未重排字符且 `_char_positions` 无界跳飞，缺数字中间保护与自嵌套防护 | `pass3_layout.py`, `pass4_guard.py`, `index.html` | 上标逐簇折叠；`_block_chars_from_page` 重排；`_char_positions` 限窗；禁拆邮编/纯数块；前端 `<sup>` 渲染 | `test_superscript_folding.py` |
| `FIX-020` | 12-20 | 前端单行带内联样式/上标块竖向堆叠并压住下段（`bone_metastases` P12 `p11_b23`） | `FIX-012` 与 `FIX-019` 叠加：`.dst-text-preview` 为 `flex-direction:column`，而 `if (flow)` 将 `<span>`/`<sup>`/文本直接挂到根节点导致竖排 | `index.html` | `if (flow)` 必须先包进单个 `<div style="width:100%">` 再调用 `pushStyled` | `test_index_html_wraps_flow_paragraph_in_single_block_child` |
| `FIX-021` | 12-20 | 双栏论文大量行间重叠（`pb2_adsorption` P2 碎成 35 块） | 行颜色取首字符而非众数，灰色引用开头/长引用行把整段切成黑灰交替单行块；前端单行段落走 `flow` 折成 2 行叠加 `overflow:visible` 压住下段 | `pass3_layout.py`, `index.html` | 行/块取众数 RGB；异色续行共享 `>=2` 字符允许合并；`isFlowParagraph` 限 `nLines>=2` | `test_citation_paragraph_merge.py` |
| `FIX-022` | 12-20 | 视觉模型已框出整段但两端对齐碎片/纯色引用行/缩进两行段仍被 Pass 3 切碎乱序（`pb2_adsorption` P2 16块、P3 27块） | `merge_same_row_lines` 仅用于碎片回收，未在 `_VISION_PROSE_LABELS` 框内先行缝合；`_should_merge_lines` 对视觉框内与裸行套用同样严苛的颜色/缩进阈值 | `pass3_vision_fusion.py`, `pass3_layout.py` | `merge_same_row_lines` 新增 `max_gap_mult=2.2`（取众数 RGB，禁用在 `table`）；框内放宽样式切分但保留小标题/列表/段尾硬切分 | `test_milestone2_vision_fusion.py` |
| `FIX-023` | 12-20 | `zh->en` 双语画册把英文标题 `CEMENTED CARBIDE` 反向翻成「硬质合金」（`job_9d4136bdf0` P1/P4，且触发 85 次无谓重试） | 缺单块目标语透传，强制回声校验逼模型反向翻译；`validate_translation_detail` 未拦截非 CJK 目标语输出汉字，脏结果写入 TM | `pass6_translator.py`, `corpus/_cache/tm.sqlite`（清理 3 条脏缓存） | `is_already_target_language` 限非拉丁→`en`（纯 ASCII）与非 `ja`/非 `zh`→`zh`；校验拒绝非 CJK 目标含 CJK/假名/谚文并透传 `target_lang` | `test_bilingual_and_partial_scan_fixes.py` |
| `FIX-024` | 12-20 | 扫描画册 P2 残缺英文文字层骗过预检，`工厂全貌`/设备中文名全漏翻（`job_9d4136bdf0` P2） | `max_img_cov=1.00` 但残留 121 字符使预检判 `native_mixed`；嵌入图片 OCR 过滤 `<14` 汉字且忽略整页底图 | `pipeline.py`, `ocr_inpaint.py` | 满幅稀疏页（`cov>=0.85`, `chars<220`）用同尺预处理 OCR 探测升级 `ocr_inpainted`；`allow_short_titles=bool(translate_images)` 放行短标题 | `test_bilingual_and_partial_scan_fixes.py` |
| `FIX-025` | 12-20 | A3 工程图左下角注释行距重叠、字号被撑大且跨栏粘连（`apc_mge` `job_02ee3291d9` P1 `MARK FOR 1. ASSEMBLY...`/`PALLETS A. USE ONLY...`/`305 305 305`、P6 `70 8.5 20...`） | 外框图签把整张画布建为 `colspan=21` 合并单元格；`_emit_grid` 的 `merged_cell and same_baseline` 无视横向间距与字号强行粘合远距标注/尺寸 | `pass3_layout.py` | 超大合并画布格（`colspan>=3` 且 `>=50% W × >=18% H`）降级 `frame_boxes`；合并格改用 `merge_same_row_lines(..., max_gap_mult=3.0)` 仅缝合 `检|验` 等近距同字号碎字；`nxt_y0` 按水平重叠计算 | `test_table_translation_regressions.py` |
| `FIX-026` | 12-20 | A3 工程图重测仍有 `C.` 压住 `2.`（`job_e6c0bbc15e` P1 `p0_b14` `lay_y=[701.7,700.9]` 反转）、`5.` 微压 `6.` 及 `A.`/`B.` 合并 | 释放画布框后 `±2pt` 容差把 `C.` 吸进下方 `r8_c1`；`_make_block` `cell_multi=True` 用 `max(cell.bbox[1]+pt, y0)` 把行下推并反转 bbox；`_LIST_START_RE` 未覆盖 `A. `/`B. ` | `pass3_layout.py` | 先严格包含匹配且禁止画布内行回退 `±2pt`；`cell_multi=True` 时 `ly0=y0` 且防反转；句末/列表后的 `_ALPHA_DOT_LIST_RE` 拆段 | `test_table_translation_regressions.py` |
| `FIX-027` | 12-20 | 曲字规格表表格线断开且冒出 13 处 `______` 假下划线并跨列合并（`nanlite_forza_150` `job_3845f55ca8` P2 `______ CRI`/`2M ______ 3M`） | `_merge_fill_blank_ocr_lines` 把连续表格横线误判成填空下划线并扩框吞掉竖线；`inpaint_page_image` 擦文字时把贯穿框外的细灰表格线一并擦除 | `ocr_inpaint.py` | 新增 `_rule_continues_under_box` 拦截连续表格横线；`_build_external_rule_preserve_mask` 在纯色/TELEA 后还原延伸出框外的细横竖线（不保框内下划线） | `test_milestone3_ocr_inpaint.py` |
| `FIX-028` | 12-20 | 缺少覆盖 `FIX-001~027` 真实样卷的 0-Token 自动回归门禁 | 原 `qa_gate.py` 盲区覆盖不到反转框、目标语混字、假下划线、表格线擦断与扫描页漂白，只能人工翻页 | `qa_gate.py`, `scripts/golden_gate.py`, `scripts/gate.sh`, `corpus/golden_manifest.json`, `corpus/golden_baseline.json` | `_evaluate_ocr_pixel_fidelity` 必须按 `ocr_render_scale` 渲染并复用 `_build_external_rule_preserve_mask`；`_count_wrong_script_blocks` 跳过 `dst==src`/回退块防误报 TM 未命中 | `test_golden_gate.py`, `./scripts/gate.sh l2-only` |
| `FIX-029` | 12-20 | 四栏规则书中文大量右溢跨栏重叠（`spirit_island` `job_3bfa3e1f73` P1/P2 `p0_b11` 宽 `171pt` 竟渲到 `x=301.9`） | `pass7_typesetter._SPAN_STYLE_CACHE` 仅按 `(fam, bold, italic)` 缓存；`_wrap_spans` 首测 `" "` 把西文字体永久缓存，后续中文按 `.notdef` 窄宽低估 ~36% | `pass7_typesetter.py` | 缓存键加 `eff_script` 并补 `\u4e2d`/`\u0627` 探测；`_style_at` 默认取块自身粗斜体；实测 P1 碰撞 `39→0`、P2 `50→0` | `test_spirit_island_fixes.py`, 实测 `p0_b11` `x1=191.9` |
| `FIX-030` | 12-20 | 蓝底标题后残留英文虚影（`OF PLAY [p8]`、`DEFEAT [p12]`、`ANDS [p13]`） | 原文档在矢量标题下叠了纯黑 `/SMask` 柔光投影小图（`/Image42,44,47...`），TJ 擦字不删 `/Image` XObject | `pass5_clean_base.py` | `_find_text_drop_shadow_image_ops` 仅丢弃紧贴未锁矢量文字且 `/SMask` 可见像素单色（`std<=12`）的 `Do`；P1 保留全部 10 个彩标/Logo | `test_spirit_island_fixes.py`, 实测 P1 `Do 30→10` |
| `FIX-031` | 12-20 | 内嵌逆时针旋转 90° 难度表漏译且乱码（`spirit_island` P4 `p3_img6` / P8 `p7_img5` 仅出 4 条 `THENG GOM`） | `extract_embedded_image_prose_blocks` 仅跑正立 OCR；`pass7_typesetter` 未交换 ±90° 宽高；`pass9_writer` `-90°` 起点误取顶部 `ly0`；前端缺旋转预览 | `ocr_inpaint.py`, `pass5_clean_base.py`, `pass7_typesetter.py`, `pass9_writer.py`, `index.html` | 弱/竖条占比高时探测 `±90°` 并在正立帧去重后反算 bbox；`pass5` 紧缩 `0.5pt` 按行擦；`pass7/9/index.html` 对齐 `-90°/+90°` | `test_spirit_island_fixes.py`, 实测 P4 `33` 块 `0` 越界 |
| `FIX-032` | 12-20 | 前端 HTML 模拟排版与导出 PDF 存在字宽/断行/样式漂移（`FIX-012/020/021` 类根因） | 右栏用浏览器 CSS 字体重新排版，与后端 HarfBuzz + 嵌入子集字体双端不一致 | `pass9_writer.py`, `app.py`, `index.html` | 抽取 `_collect_texts_by_spec`/`_overlay_page_in_pdf` 并新增原子 `render_single_page_pdf`；API `variant=translated` 按页内容 SHA-1 缓存；右栏默认 `#chkTruePdfRight` + 透明 `.dst-box` 热区，保留 DOM 回退模式 | `test_true_pdf_preview.py`, 实测 P1 与导出 `max_diff=0` |
| `FIX-033` | 12-20 | Pass 3 依赖全局启发式拼凑，CAD/包装外框反复粘连建表且各板式参数互打架 | `_detect_table_grids` 在整页矢量上无界聚类；无页型路由；视觉正文框内遇长 URL/单词前的短行仍过早断开 | `pass3_vision_fusion.py`, `pass3_layout.py` | 新增 `PageLayoutProfile`/`classify_page_archetype`/`clip_vectors_to_bbox` 与 `_detect_tables_with_vision`（无视觉自动回退）；框外仅放行 `>=3×3` 非图非画布真表 | `test_pass3_vision_skeleton.py`, `./scripts/gate.sh l2-only`（`apc_mge` 溢出 `7→3`） |
| `FIX-034` | 12-20 | 前端满屏紫色圆点手柄完全遮挡译文（120 块 ≈ 960 个常驻 `.handle`）且左栏默认满屏虚线框 | `.handle` 未限定选中态且无条件创建 DOM；`.src-box`/`.dst-box.warn` 默认画框 | `index.html` | 手柄改为仅选中未锁块懒挂载并缩至 `7px`（`compact-h`/`compact-w` 隐藏中点）；左右默认纯净阅读态，预警改 `5px` 角标；支持点空白/`Esc` 取消选中 | `test_true_pdf_preview.py` |
| `FIX-035` | 12-20 | 西语画册产品图/爆炸图内大量标注漏译（`job_31bede9ed6` P2 `工厂全貌`/`注射机`/`烧结炉`、P9 `手机摄像头模组`/`表扣`/`MIC底座` 全被锁成 `locked=True`），P3 段落被大 `image` 框截断 | `cluster_lines_into_blocks` 对 OCR 页也启用了 `image` 框锁定；重叠大 `image` 框抢走小 `text` 框内的行，释放时落入 `unassigned` 撕裂段落 | `pass3_vision_fusion.py`, `pass3_layout.py` | OCR 页传 `lock_figure_text=False`（保留公式/图表/印章硬锁）；小语义框优先于大 `image` 框；释放行优先回归 `sem_buckets` | `test_brochure_callout_and_spread_fixes.py`, 实测 P2 `locked 9→3`/P9 `9→2` |
| `FIX-036` | 12-20 | 双页跨页画册左页长译文右扩横扫过中缝越界（P3 `p2_b6` `322→652pt`、`p2_b62` `525→632pt`，越过中缝 `595pt`） | `_horizontal_clearance` 缺双页中缝护栏，且对宽正文块无右扩上限，直接撑成单行长条 | `pass7_typesetter.py` | `width>=height*1.25` 双页画册左页上限 `mid-12pt`；`cur_w>=140pt` 正文/图注/页脚右扩上限 `max(cur_w*1.28, cur_w+54pt)` | `test_brochure_callout_and_spread_fixes.py`, `./scripts/gate.sh l2-only` |
| `FIX-037` | 12-20 | 黄金门禁缺西语画册（`mim#es` P2/3/9）与四栏规则书（`spirit_island` P1/2/4）样卷，且抓不到 OCR 标注被误锁漏译 | `golden_manifest.json` 未支持同 PDF 多语言配置 `id` 与 `translate_images`；`qa_gate.py` 无误锁可译块指标 | `qa_gate.py`, `scripts/golden_gate.py`, `corpus/golden_manifest.json`, `corpus/golden_baseline.json` | 新增 `_count_locked_translatable_blocks`（仅审 `ocr_inpainted` 非页眉页脚/公式块）；基线扩至 11 份并收紧 `apc_mge` 溢出 `7→3` | `test_golden_gate.py`, `./scripts/gate.sh l2-only` |
| `FIX-038` | 12-20 | 每次换目标语言翻译都会重跑 Pass 0–5 OCR 与底板剥离 | Web 入口仅 `POST /api/v1/jobs` 新建任务，未暴露同任务多语接口也无 `parse_key` 复用缓存；SSE 按 `job_id` 单通道易串事件 | `app.py`, `index.html` | 新增 `POST /api/v1/jobs/{id}/translate`（已译秒切、未译复用底板）与 `parse_key` 克隆复用（保删除隔离）；SSE 改为 `(job_id, lang)` 隔离；历史抽屉支持多语标签直切（并顺手恢复 `.handle` 的 `border-radius: 50%` 空格以通过契约测试） | `test_shared_base_multilang.py`, `test_e2e_render_and_api.py` |
| `FIX-039` | 12-21 | SGS 报告 P4 `oxygen` 行 `Not Applicable` 被译成「青岛」、`Not Available` 被盖成免责声明（`job_ad7b23e514` `p3_b114/115/116` 撞号） | `rebuild_page_blocks` 在 `_merge_duplicate_blocks`/`_merge_intertwined_fragments` 删减 3 块后未重排 `b.id`，随后竖排块与 `pipeline.py` 的 `extract_embedded_image_prose_blocks` 用 `len(blocks)+1` 起号导致与表格单元格撞号，Pass 6 按 `block.id` 回填覆盖 | `pass3_layout.py`, `pipeline.py`, `qa_gate.py`, `scripts/golden_gate.py`, `app.py`, `corpus/golden_baseline.json` | Pass 3 出口强制顺序重排 `b.id`/`reading_order`；下游用 `_next_block_idx` 取最大编号 `+1`；门禁新增 `duplicate_block_ids==0` 红线；`_PARSE_CACHE_VERSION="v2"` 淘汰旧含撞号底板缓存（基线同步更新 `shandong` 因 TM 命中 `59%→100%` 致 `overflow 27→40`） | `test_golden_gate.py`, `./scripts/gate.sh l2-only`, 实测 SGS P4 `121/121` 唯一 |
| `FIX-040` | 12-21 | 黄金回归门禁尚未覆盖最新反馈的 SGS P4（`ru`）与粉末冶金轴承画册 P2/9（`ko`），且缺少“反馈样卷必入回归集”的长期规则 | `corpus/golden_manifest.json` 仅含 11 份历史样卷；`GEMINI.md` 未固化新问题 PDF 自动归档进门禁的强制流程 | `corpus/golden_manifest.json`, `corpus/golden_baseline.json`, `GEMINI.md` | 门禁扩至 13 份并固化规则：凡用户反馈新的 PDF 排版/渲染/翻译问题，验证后必须归档加入 `golden_manifest.json`、刷新基线并跑通 `./scripts/gate.sh l2-only`（两份新样卷硬红线全 0，画册全指标 0） | `./scripts/gate.sh l2-only`（13 docs PASSED） |
| `FIX-041` | 12-21 | 轴承目录 P9 韩语预览左栏产品中英文说明缺失、右栏看似“多出文字”（`job_924f2de693`） | 左栏默认勾选 `#chkVectorLeft`（「原稿矢量渲染」）走浏览器 PDF.js，但 `getDocument` 未配 `cMapUrl`/`cMapPacked`，遇到无 `/ToUnicode` 的 `Adobe-GB1` CFF CID 字体（`/C0_1`）静默画空白，而右栏后端 PDFium 正常译出 | `src/fidelpdf/server/static/index.html`, `tests/test_true_pdf_preview.py` | `#chkVectorLeft` 默认不勾选以保持左右同源 PDFium 渲染；手动勾选时 `loadPdfJs()` 记录 `pdfjsBaseUrl` 并给 `getDocument` 传 `cMapUrl`/`cMapPacked`/`standardFontDataUrl` | `test_true_pdf_preview.py`, `test_e2e_render_and_api.py`, `./scripts/gate.sh l2-only`（13 docs PASSED） |
| `FIX-042` | 12-21 | APU 录取通知书 P2/P4/P5 列表圆点与译文严重错位（`job_a837c9c70c`，最大偏移 112pt） | 原文档用独立矢量圆路径（`m c c c c f`）画项目符号，Pass 5 原样冻结在 `clean_base.pdf`，而 Pass 7 `_compact_vertical_flow()` 将译后段落大幅上移；且悬垂单行文本符号旁的多行段落未加入 `row_aligned_ids` | `schema.py`, `pass5_clean_base.py`, `pass7_typesetter.py`, `pass9_writer.py`, `app.py`, `tests/test_vector_list_markers.py`, `corpus/golden_manifest.json`, `corpus/golden_baseline.json` | 矢量圆/方点提升为 `BlockIR.list_marker` 并擦除原路径，Pass 9 随 `layout_bbox` 首行重绘；散点/CAD 护栏（`off_col>=6`）与复杂图标 `fixed_left_marker` 锚定；`_PARSE_CACHE_VERSION="v3"` 淘汰旧底板 | `test_vector_list_markers.py`（4 passed）, `./scripts/gate.sh l2-only`（14 docs PASSED）, P4/P5 目检 |
| `FIX-043` | 12-21 | 核心翻译 6 项系统优化：`doc_summary`/`preset` 未生效、缺品牌保护、仅查中译英混字、非真正流式出图、跨页串上下文/`flow_link` 丢样式、前端未显示精简原译 | `_build_batch_system_prompt` 忽略 `doc_summary`/`preset`；预扫仅看前 3 页且缺 `do_not_translate`；`run_pass6_translate` 全书等完才回调 `on_page_done`；`prev_tail` 取去重列表前项；`flow_link` 硬设 `has_spans=False`；检查器未渲染 `dst_text_origin` | `schema.py`, `pass6_translator.py`, `pipeline.py`, `index.html`, `tests/test_translation_core_opt.py` | 保持 `static_prefix` 不变；`_contains_term(term, haystack)` 严格按序；全书 8 页分层抽样 + `do_not_translate` 保护；对称多语残留校验 + `ko/ja/ru` 透传；按页分批流式 `on_page_done` + 压缩后重推 `page_ready`；同栏 `prev_tail` + 宽短词规范化去重；`flow_link` 透传 `<sN>`；前端 `.compressed` 角标与一键还原原译 | `test_translation_core_opt.py` 等 76 passed, `./scripts/gate.sh l2-only`（14 docs PASSED） |
| `FIX-044` | 12-22 | 全量测试红灯（`tm.sqlite` 混入测试桩记录）、`shorten` 放行 `Безопасн.` 晦涩截断、单块/单页重译不一致、QA 门禁假绿（不判溢出/缩比/术语未命中/混字）、`/Info` 元数据未译且书签与标题不一致 | `tests/conftest.py` 缺全局 `FIDELPDF_TM_PATH=off`；`shorten_text_with_llm` 仅查变短；`retranslate_*` 缺统一重试与 TM 回写；`qa_gate.py` 缺 `verdict`/`review_blocks` 且未拦 `wrong_script`；Pass 0/6/9 未打通 `docinfo` 与书签对齐 | `tests/conftest.py`, `schema.py`, `pass6_translator.py`, `pipeline.py`, `qa_gate.py`, `pass9_writer.py`, `tests/test_qa_and_metadata_opt.py`（另同步 `README.md` 用例数至 343，未混入本次提交） | `conftest` 全局隔离 TM 并清理 7 条测试桩脏记录；`_is_over_abbreviated` 拦截截断词并透传 `do_not_translate`；重译统一校验重试与回写；QA 输出三态 `verdict` + `wrong_script==0` 硬红线；`mock_provider` 豁免异脚本拦截；Pass 9 写出翻译后 `/Title`/`/Subject`/`/Keywords`；书签复用匹配标题 | `pytest -q`（343 passed in 47.37s）, `./scripts/gate.sh l2-only`（14 docs PASSED） |
| `FIX-045` | 12-22 | 前端暗色网格风格偏重、顶栏开关堆叠拥挤，用户要求仿 Apple Mac 官网风格改造（纯浅色方案 A） | 原 `index.html` 采用深蓝背景+霓虹渐变+高密度单行顶栏 | `src/fidelpdf/server/static/index.html`, `tests/test_e2e_render_and_api.py` | 切换 `#f5f5f7` 画布 / `#ffffff` 卡片 / `#0071e3` 胶囊主按钮 / 毛玻璃顶栏与浮层抽屉；4 个视图开关移至 `.tb-status` 右侧 `.tb-toggles`；保留全部 DOM ID、默认值与交互逻辑 | 9 个前端/预览/回归测试文件（55 passed in 10.51s）, `./scripts/gate.sh l2-only`（14 docs PASSED） |
| `FIX-046` | 12-22 | Coral 品牌规范 P34/35 字母表样张被硬编成「品牌字体示例」或挂假预警、`Lorem Ipsum` 被意译，且 `P34` 角标压住左上角标题（`job_55bcb8a69e`） | Pass 4 仅锁纯数字未锁字母表/Lorem 字体样张；`_looks_translatable` 误放行；`.page-badge` 定位在页面内部 `top:10px` | `pass4_guard.py`, `pass6_translator.py`, `index.html`, `app.py`, `tests/test_typeface_specimen_guard.py`, `corpus/golden_manifest.json`, `corpus/golden_baseline.json` | 新增 `is_typeface_specimen()`（Pass 4 锁定 + Pass 6 兜底跳过）；`.page-badge` 移至卡片外上方 `top:-23px`；`_PARSE_CACHE_VERSION="v4"` 淘汰旧底板；样卷归档入黄金门禁（14→15 份） | `test_typeface_specimen_guard.py` 等 38 passed, `./scripts/gate.sh l2-only`（15 docs PASSED） |
| `FIX-047` | 12-22 | 借鉴 BabelDOC 思路（零 AGPL 源码拷贝）补齐术语抽取覆盖率、跨批双语连贯性、译后一致性审计修复、跨页合句与 CSV 术语表 | 预扫仅采样 8 页易漏正文后半段缩略词/专名；批间仅有纯源文 `prev_tail` 且同页并发；缺少译后短词统一与 `WARN_TERM_MISS` 轻修；未标记页边页眉页脚切断 `flow_link`；前端缺少 CSV 术语导入导出 | `pass6_translator.py`, `pass3_layout.py`, `index.html`, `tests/test_semantic_consistency_opt.py` | 0-Token 全书候选采集（含 CJK 2–6 字 n-gram 去冗余）+ `v3|` 缓存键；同页顺序传双语 `SRC \| DST`（不破坏 `static_prefix`）；Pass 6d 无预警 0 LLM 调用、有预警最多 2 批轻修回写 TM；跨页 `flow_link` 跳页边行并拦跨页断层与列表拼接；前端 UTF-8-BOM CSV 导入导出 | `pytest -q`（351 passed in 55.09s）, `./scripts/gate.sh l2-only`（15 docs PASSED） |
| `FIX-048` | 12-22 | 并发翻译下绝大多数单批页面拿不到前页上文（`FIX-047` 仅查同页） | `_find_same_column_prev_context()` 未支持 `prev_page` 跨页回退，并发冷翻译时单批页丢失跨页指代衔接 | `pass6_translator.py`, `tests/test_semantic_consistency_opt.py` | 零降速方案 A：同页无前文且页内无更早正文块时，取 `p-1` 末段正文（必带 `SRC`，已译/缓存则机会式附带 `DST`）；校字号差 `<=1.5pt` 及 `y1>=0.45H` 或水平重叠防浮注串扰；保留 `_find_same_column_prev_tail` 兼容 | `pytest -q`（352 passed in 57.04s）, `./scripts/gate.sh l2-only`（15 docs PASSED） |
| `FIX-049` | 12-22 | 跨页表格缺少续表关联：无重复表头续页丢列义（如 `Power` 列 `Light` 易误译）、同列跨页断格各自孤立翻译 | `TableGrid` 无续表元数据；`finalize_cross_page_layout()` 与上文锚点均跳过 `table_cell_ref` | `schema.py`, `pass3_layout.py`, `pass6_translator.py`, `tests/test_semantic_consistency_opt.py` | `TableGrid` 新增 `continued_from_grid_id`/`has_repeated_header`/`inherited_headers`；Pass 3 校验列界对齐与无阻断正文后传播表头并对同列未完结断格建 `FlowLink`；Pass 6 仅对无重复表头续页注入 `table_cell (col: <hdr>)`（零降速、保 `static_prefix`） | `pytest -q`（353 passed in 58.28s）, `./scripts/gate.sh l2-only`（15 docs PASSED） |

### 已知待跟踪项
- **已关闭（`FIX-018`）**：`sanrio_hello_kitty_design_sheet_ja_scan_67p.pdf` P22 透视误触发与人像过曝已修复（实测 67/67 页零 dewarp、零色偏）。

### 新增记录与提交模板
```markdown
| `FIX-NNN` | MM-DD | 问题现象 / 样例 | 根因 | 修改文件 | 防冲突要点（如为新约束同步写入第一节） | 回归测试 |
```
```bash
git add <本次修复的代码、测试> docs/FIX_LOG.md
git commit -m "FIX-NNN: <一句话摘要>"
# 回溯示例：git log --oneline --grep="FIX-NNN"
```
