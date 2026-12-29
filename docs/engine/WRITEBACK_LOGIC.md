# 译文回贴（Write-Back）逻辑梳理

> 范围：Pass 6 产出 `dst_text` 之后，到成品 PDF 落地之间的全部逻辑。
> 代码锚点：[pass7_typesetter.py](../src/fidelpdf/passes/pass7_typesetter.py)（决策）、[pass9_writer.py](../src/fidelpdf/passes/pass9_writer.py)（落地）、[geometry.py](../src/fidelpdf/geometry.py)（坐标）、[embedder.py](../src/fidelpdf/fonts/embedder.py)（字体/测宽）、[pass5_clean_base.py](../src/fidelpdf/passes/pass5_clean_base.py)（擦原字）。

## 0. 一句话

回贴 = **擦原字（Pass 5）→ 求可行解（Pass 7）→ 写内容流（Pass 9）**。
Pass 7 只做决策（不改 PDF），Pass 9 只做落地（不再做决策）；两者共享同一套 HarfBuzz 测宽和同一套「视觉坐标 ↔ PDF 坐标」变换，因此「算出来的宽度」与「画出来的宽度」必然一致。

## 1. 四段职责边界

| 阶段 | 输入 | 输出 | 是否改 PDF |
| :--- | :--- | :--- | :--- |
| Pass 5 擦原字 | `source_ref.pdf` + `base_locked` | `clean_base.pdf`（原字被 `-Width` TJ 补偿式删除，版面留白） | 是（生成底板） |
| Pass 7 排版决策 | `BlockIR.layout_bbox` + `style` + `dst_text` | `TypesetResult`（字号/行距/字距/断行/告警） | 否 |
| Pass 9 落地 | `clean_base.pdf` + `TypesetResult` | `output_{lang}_{mode}.pdf` | 是（追加覆盖层） |
| QA 门禁 | 三方（源/底板/成品） | 6 项红线指标 | 否（只读校验） |

**为什么必须先擦**：原字是矢量 `<gid>` 序列，不擦掉就会和新译文重影。Pass 5 用「把被删字符的宽度用 TJ 数字补回去」的方式留出等宽空白，所以 `layout_bbox` 在擦除后依然成立——这是回贴能复用原坐标的前提。

## 2. 数据契约

### 2.1 输入侧（Pass 7 读）

| 字段 | 语义 | 谁写 |
| :--- | :--- | :--- |
| `layout_bbox` `[x0,y0,x1,y1]` | 视觉坐标（左上原点，Y 向下，pt）的文本框 | Pass 3 |
| `style.font_size` / `line_height` / `align` / `valign` | 原字号、原行距倍数（默认 1.2）、对齐、垂直对齐 | Pass 3 |
| `style.font_family` / `is_bold` / `is_italic` | 字体族（sans/serif/mono）与变体 | Pass 3 |
| `writing_mode` / `rotation` | 横排/竖排、块旋转角（度） | Pass 2/3 |
| `dst_text` | 译文（仅纯文本；`{{KEEP_n}}` 仍是占位符） | Pass 6 |
| `protected_tokens` | `{{KEEP_n}}` → 行内公式 XObject / 保留文本 | Pass 4 |
| `spans` | 行内富文本段：`dst_start/dst_end/is_bold/is_italic/color_rgb` | Pass 3 + Pass 6 |
| `table_cell_ref` / `table_grids` / `image_blocks` / `h_dividers` | 硬锚点与障碍物 | Pass 3 |

### 2.2 输出侧（Pass 9 读）

```
TypesetResult(
  fitted_font_size, fitted_line_height, letter_spacing,
  lines:       ["每行纯文本", ...],
  line_tokens: [["{{KEEP_0}}", "后半句"], ...],   # 公式原子不拆
  warning: WARN_OVERFLOW | None
)
```

**关键不变量**：`line_tokens` 里的 token 要么是纯文本片段，要么是完整的 `{{KEEP_n}}`（对应一个 `inline_formula` XObject）。Pass 9 靠它决定「这一小段该画字还是该贴公式」。

## 3. 三条入口路径（同一套 Pass 7/9）

| 入口 | 触发 | 行为 |
| :--- | :--- | :--- |
| 全量翻译 | `translate_lang_async` → 逐页回调 `typeset_page` | Pass 6 每翻完一页立刻排版，UI 边翻边出 |
| 导出 | `render()` → `run_pass7_typeset` 全量重排 → `run_pass9_write` | 幂等重排，保证落盘前状态最新 |
| 增量编辑 | `patch_ir` / `retranslate_block` / `retranslate_page` | 只重排 touched_pages；锁变更触发单页 CoW 重剥离底板 |

## 4. Pass 7 决策树（`_fit_single_block`，逐块）

### 4.1 输入归一化

1. 取 `text = dst_text ?? src_text`；用 `expand_display_tokens` 拆出「纯文本」用于选字体（`resolve_font`，含系统回退链）。
2. `box_w = max(x1-x0, 10)`、`orig_fs = max(font_size, 4)`、`orig_lh = max(line_height, 1.05)`。
3. **可用预算**：
   - `avail_w = _horizontal_clearance()`：向右可借宽，受栏间距、同行右邻块、表格边框、图片障碍限制；
   - `clearance_h = _vertical_clearance()`：向下可借高，受表格行下边、下方块、图片限制；
   - `min_gap = max(6, orig_fs*0.42)`、`bottom_gap = _min_bottom_gap()`（标题/图前强制呼吸区）。
4. **硬锚点判定** `_is_hard_anchor`：表格单元格、有底色块（`bg_color_rgb`）、locked、user_edited、与 locked/表格/图片纵向相交的块 → 禁止任何位置漂移。
5. `min_fs = max(orig_fs*0.65, min(6.0, orig_fs))`——可读性下限，任何阶梯都不许击穿（Stage 6 兜底除外，见 4.3）。

### 4.2 阶梯（先无损，后降级；命中即停）

| 阶梯 | 手段 | 条件/上限 |
| :--- | :--- | :--- |
| Stage 0 | 原框原字号，只调**舒适行距** | 行距候选由 `_script_leading_candidates` 按脚本给：CJK 1.54/1.46/1.38…、RTL/Indic 1.48…、拉丁 1.38…，且 ≥ orig_lh |
| Stage 1 | 原字号**向右借宽** | `eff_w = avail_w`（仅当 > box_w+2） |
| Stage 1b | 右贴边单行标签**向左借宽** | 重设 `x0 = x1 - new_w` 并强制 `align=right` |
| Stage 1c | 同行右邻标签**顺移**（`_try_nudge_right_row_sibling`） | 仅 `[标题][角色] [日期]` 这类 flex 行；gap 10~16pt |
| Stage 2 | 原字号 + **向下借高**（`borrow_h`） | `borrow_cap = max(box_h_raw, clearance_h - bottom_gap)` |
| Stage 3 | 原字号 + **弹性下推**（`_elastic_push_down`） | `extra_h ≤ max(orig_fs*3.5, box_h_raw*0.75)`；`ocr_inpainted` 页禁用（扫描底图有边框） |
| Stage 4a | 等比缩字 0.95→0.80 | 行距 ≥1.18，可叠加下推（≤0.8*max_push） |
| Stage 4b | 原字号 + 行距/字距压缩 | `(1.12,-0.015)`、`(1.05,-0.03)` |
| Stage 4c | 缩字 0.92→min_fs + 字距 -0.015~-0.03 | 最后的有损压缩 |
| Stage 5 | **Tier 4 LLM 缩句** | 仅当 `needed_h > fit_h*1.10` 且非 user_edited；会**改写 `dst_text`** |
| Stage 6 | 向下扩张（≤25% 盒高）或**防重叠缩字** | 都失败则 `hard_floor = max(min_fs, 4.0)` + `WARN_OVERFLOW`，**不丢字** |

### 4.3 提交动作（`_commit_typeset`）

- 宽：若 `max_lw + 2 > box_w` 且 `avail_w` 更大 → 扩 `x1`（不扩过 `avail_w`）；
- 高：若需要的行高 > 原盒高且有 `max_h_cap` → 扩 `y1`；
- 写回 `TypesetResult`；所有「扩 / 下推」都是**幂等**的（可重排，见 `tests/test_milestone1_pillars.py::test_typeset_idempotent`）。

### 4.4 表格行同步（`typeset_page` 尾部）

- 同网格 `uniform_row_font_sync` 的行：单段落单元格取**中位数**字号（不是最小，避免一个异常格拖垮整行），多段落单元格保持自身更紧字号；
- 抬到行字号会导致 `needed_h > box_h*1.05` 时**放弃抬高**并保留 `WARN_OVERFLOW`（宁可不齐也不叠行）。

### 4.5 纵向收紧（`_compact_vertical_flow`）

仅 `native_vector` 页、仅「非硬锚点 + 非表格 + 无底色 + 横排 + 正文/标题/列表 + 非页眉页脚」的块；当下方空隙 > `target_gap + 5pt` 且中间无逐栏屏障（`_has_vertical_barrier`：块/表格/图片/`h_dividers`）时上提，消除译文变短后的死白。

### 4.6 竖排专项（`_fit_vertical_block`）

- 译文仍以 CJK 为主（`_vertical_cjk` 占比 ≥0.5）→ 真直排：每列 `per_col = box_h / (fs*1.05)` 字，列 `max_cols = box_w / (fs*1.05)`，从右向左；
- 译文变拉丁 → 强制 `rotation = 90`，用 `box_h` 当行宽重新断行（`_wrap_and_measure(..., box_h)`），`box_w` 限制列数。

## 5. Pass 9 落地几何（`_build_page_overlay_bytes`）

### 5.1 每页覆盖层

- 仅处理 `route_channel ∈ {native_vector, ocr_inpainted}` 且「存在未锁 + 已排版块」的页面；
- 覆盖层包成 `q ... Q` 后**追加到 `/Contents` 末尾**（= 原内容之上）；红章再追加在其后（最顶层）；
- 字体按 FontSpec 挂到该页 `/Resources/Font`，资源名 `/FidelF{idx}`。

### 5.2 基线锚定

```text
total_h = fs + (n_lines - 1) * fs * lh
valign=top    : y0 = ly0 + 0.85*fs
valign=middle : y0 = ly0 + (box_h - total_h)/2 + 0.85*fs
valign=bottom : y0 = ly1 - total_h + 0.85*fs
第 i 行基线(未旋转) = y0 + i * fs * lh
```

`0.85` 是经验 ascent 比（近似字面顶到基线），不是字体 hhea ascent——跨字体漂移源，见 D1。

### 5.3 对齐

`line_w` = 逐 token 形状推进求和（公式 token 用 `bbox_size[0]`）。
`left → x=lx0`；`center → lx0+(box_w-line_w)/2`；`right → lx1-line_w`；`justify` 目前等同 left（D2）。

### 5.4 TJ 发射与宽度自洽

每次文本段输出：

```text
BT /FidelF{k} 1 Tf [a*fs b*fs c*fs d*fs e f] Tm [<GID:04X> adj ...] TJ ET
adj = default_width_1000(gid) - x_advance_em
```

PDF 里正 `adj` 是左移，因此 `x_advance > 默认宽`（负字距 / 正 letter_spacing）时自动右移，与测宽同源。
字距通过 `shape_line(..., letter_spacing_em)` 进入 x_advance（末字不计），保证**测宽 = 断行 = 实际推进**三处一致。

### 5.5 坐标变换（[geometry.py](../src/fidelpdf/geometry.py)）

- `visual_to_pdf_point`：按 `/CropBox` + `/Rotate`（0/90/180/270）做四象限映射；
- `visual_to_pdf_text_matrix`：用 `(vx±1, vy)` 与 `(vx, vy-1)` 两点差分求 PDF 单位基 `(ax,ay)/(cx,cy)`，再叠加块旋转：
  - 视觉 +X ⇒ `(cos*ax - sin*cx, cos*ay - sin*cy)`
  - 视觉上方 ⇒ `(sin*ax + cos*cx, sin*ay + cos*cy)`
- 于是同一 `(vx, vy_baseline)` 在任意页旋转/块旋转下都落到同一视觉位置。

### 5.6 特殊形态

| 形态 | 处理 |
| :--- | :--- |
| 旋转块 | 行沿视觉向下 `(cos_r, sin_r)` 的垂直向推进：`line_vx = lx0 - li*fs*lh*sin_r`、`line_vy = y0_base + li*fs*lh*cos_r`，align 偏移叠加同向分量 |
| 竖排 CJK | 每列 `col_vx = lx1 - col_idx*fs*lh - 0.9*fs`；每字 `vy = ly0 + row_idx*fs*1.05 + 0.85*fs`；逐字独立 `BT/TJ`，跳过空白 |
| 行内富文本 | 按 `dst_start/dst_end` 把一行切成 `(text,bold,italic,rgb)` 段，逐段换字体（`span_handles`）与颜色（`rg`/`k`），段末恢复默认色 |
| 行内公式 | `q [mat] cm /Fm_xxx Do Q`，光标按 `bbox_size[0]` 推进（旋转时沿 `(cos,sin)`） |
| 红章 | 译文之后 `_mount_foreground_overlays` 以 RGB + 灰度 `/SMask` 贴顶层，模拟「先印字后盖章」 |

## 6. 字体与可复制性（Pass 8）

- 按 `(path, font_number)` 子集化：`CIDFontType2` + `Identity-H` + `/W` 宽度表 + `/ToUnicode`；
- `/ToUnicode` 由 HarfBuzz cluster 反推，连字也能复制/检索出原字符；
- `spans` 出现粗/斜变体时预先注册变体字体，避免 `Tf` 指向缺失资源。

## 7. 导出三模态

| 模式 | 布局 | 链接/大纲 |
| :--- | :--- | :--- |
| `mono` | 单页译文 | outline 原页码 |
| `dual_side` | 左源右译（页宽 ×2） | 译文列 `/Rect` 右移 `+vw`，双向 `/Link` 重映射 |
| `dual_alt` | 偶源奇译交错 | outline 页码 ×2 |

`slice_only=True` 时剔除 `out_of_range_bypass` 页（见 D5）。

## 8. 不变量与验收

1. **未锁块必须有 `typeset_result` 才画**；locked 块保留原字（Pass 5 未删），二者互补不重影。
2. **重排幂等**：`typeset_page` 可重复执行，`layout_bbox` 不无限膨胀。
3. **不丢字**：最坏情况 4pt 兜底 + `WARN_OVERFLOW`，永不静默截断。
4. **QA 6 红线**（`fidelpdf qa`）：幽灵字 0 / 容器框重叠 0 / 实渲染碰撞 0 / 超右界 0 / overflow+fallback 计数 / `min_font_scale` + 体积耗时预算。

## 9. 风险与待决策点

| 编号 | 问题 | 影响 | 建议 |
| :--- | :--- | :--- | :--- |
| D1 | 基线固定 `0.85*fs`，未读字体真实 ascender | 跨字体基线偏 1~2pt（CJK/拉丁混排可见） | 改为按 `hhea.ascent`/CFF 取真实 ascender |
| D2 | `justify` 等同 left | 段落两端不对齐 | 二选一：实现词间距均分，或从枚举里删掉 |
| D3 | spans 行首靠 `dst_text.find(probe, dst_cursor)` 反查 | 重复行、多空格、换行时偏移漂移 → 粗体/颜色错位 | `line_tokens` 携带显式字符 offset |
| D4 | 竖排 CJK 分支丢弃 spans 与行内公式，逐字 `BT/ET` | 样式丢失、内容流体积大 | 先补公式保底，再合并同列 TJ |
| D5 | `slice_only` 删页后 outlines 未按页偏移重映射（mono 分支） | 目录跳到错误页 | 建 `old_idx → new_idx` 映射后再写 outline |
| D6 | 表格行同步对多段落 cell 例外 | 同格内字号可能不齐 | 确认产品可接受，或改为按段落分组同步 |
| D7 | Tier 4 缩句直接改写 `dst_text` | 不可逆，用户看不到原译 | 保留 `dst_text_pre_shorten` 供对比/回滚 |
| D8 | 每页 `/Resources/Font` 全量挂载所有字体 | 大文档体积膨胀 | 按页收集实际用到的 handle 再挂载 |
| D9 | 缩字下限太低（0.65/6pt）、压缩提示词只给字数 | 压不准、专名被换、缩成蚂蚁字 | 下限上移 `0.85/9pt` + 两轮闭环压缩 + 可回滚 |

**优先级**：D3（可见错位）> D1（可见漂移）> D5（链接错页）> D9（缩句质量）> D2/D4/D6/D7/D8（按产品定位取舍）。

> D3 / D1 / D9 的详细修复方案、验收标准与排期见 [WRITEBACK_FIX_BACKLOG.md](./WRITEBACK_FIX_BACKLOG.md)。
