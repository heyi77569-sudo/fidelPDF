# BabelDOC 源码实证分析（对照 FidelPDF PRD v1.2）

> 取样版本：`funstory-ai/BabelDOC` v0.8.1，`git clone --depth 1` 于 2026-12-02。
> 本文只记录**源码可验证的事实**，不含推测。用于校准 [ENGINE_PRD_v1.md](./ENGINE_PRD_v1.md) 与 [SPEC_PREFLIGHT_AND_IR.md](./SPEC_PREFLIGHT_AND_IR.md) 的技术假设。

---

## Part 1：技术栈的硬事实（与你的假设冲突最大）

### 1.1 它已经不用 pikepdf，也不用 pypdfium2

`pyproject.toml` 的运行依赖里没有 `pikepdf`，也没有 `pypdfium2`。核心是：

```
pymupdf>=1.26.7,<2          ← AGPL-3.0
lopdf（Rust，vendored）      ← MIT
```

`pyproject.toml` 里 `pdfminer-six` 那一行被注释掉了（`#    "pdfminer-six==20250416"`），说明已经迁移出去。

`pymupdf` 现存用途只剩四类，都不在解析主干上：

| 文件 | 用途 |
| --- | --- |
| `babeldoc/rust_scan_service.py` | 渲染 before/after 位图，算 SSIM |
| `babeldoc/docvision/doclayout.py` | 版面检测 |
| `babeldoc/tools/executor/watermark_transform.py` | 打水印 |
| `babeldoc/tools/generate_font_metadata.py` | 字体元数据生成 |

**解析与回写全部在 Rust 里完成**，用 `lopdf` 读写。Python 只剩编排、LLM 调用、字体资产准备。

### 1.2 目录形态

```
rust/
  ir/                  IR 定义（schema.dsl.rs 986 行）+ 生成器
  ir_codegen/          DSL → Rust 代码生成（dsl/emit/validate）
  parser_core/         内容流解释器，输出 IR（24 个源文件，~1.5 万行）
  pipeline_stages/     9 个 stage（stages/ + shared/ + translation/）
  writer_core/         从 IR 重建 PDF（content/fonts/pdf/retry）
  font_core/           字体子集化与宽度表
  py_bridge/           PyO3 绑定
babeldoc/              Python 外壳（CLI、LLM、配置、docvision）
```

`rust/` 目录总行数 **92,499 行**。这是它能做到现在这个效果的真实成本。

### 1.3 「babelpdf」子包：自己实现 CMap

`babeldoc/format/pdf/babelpdf/` 下有 `cmap.py`(147)、`encoding.py`(1307)、`cidfont.py`(67)。它**自己写了 PDF 字符编码与 CMap 构造**，不依赖第三方。`encoding.py` 1307 行是 Adobe 各种编码表的内置数据。

---

## Part 2：架构分岔 —— 它是「整页重建」，不是「精确剥离」

这是与你 PRD 最根本的差异，也是理解它一切设计取舍的钥匙。

### 2.1 Writer 的做法：从 IR 重新生成整个内容流

`rust/writer_core/src/pdf.rs` 第 957 行附近：

```rust
replace_stream(doc, id, page_stream)?;
doc.get_object_mut(page)?
    .as_dict_mut()?
    .set("Contents", Object::Reference(id));
```

也就是说：**原页面流被整体丢弃，用新建的对象替换**。`page_stream` 是 `build_page_output()` 从 IR 全量序列化出来的。

对照你的 PRD：你是「保留原 stream，精确删除 `Tj/TJ`，叠印译文」。BabelDOC 是「理解原 stream → 变成结构化对象 → 忘掉原字节 → 重新画一遍」。

### 2.2 因此它不需要 `stream_op_refs` / `tj_slice`

我在 `rust/ir/schema.dsl.rs`（986 行 schema）和 `rust/parser_core/`（24 个源文件）里全文检索
`op_index`、`tj_slice`、`stream_op`、`op_ref` —— **零命中**。

原因很直接：既然是从 IR 全量重绘，就不存在「删错字节」这个问题，也就不需要「这个字属于第 37 条指令的第 2 个数组元素」这种映射。

### 2.3 代价：必须有 Passthrough 兜底

`rust/ir/src/graphic_ops.rs:377` 有：

```rust
Passthrough(&'a str),
```

`parser_core/src/lib.rs:1192` 在无法结构化理解某个操作符时，把原始文本原样存成字符串：

```rust
ir::GraphicOp::Passthrough(text)
```

而 `writer_core` 的序列化器会把它原样吐回去（`content.rs:967`）。这是「重建式」架构的必要补丁：**看得懂的重建，看不懂的原样透传**。

### 2.4 代价二：必须用像素比对事后自校验

因为「重建」无法在原理上保证无损，它在 `rust_scan_service.py` 里做了回归检测：

```python
similarity = float(structural_similarity(before, after))
```

渲染 before/after 灰度图算 SSIM，相似度不达标就把这页判为扫描页（放弃重建、保留原页）。

**这是「重建式」架构无法回避的自我怀疑机制。**

### 2.5 两种架构的取舍对照

| | BabelDOC（重建式） | 你的 PRD（剥离去式） |
| --- | --- | --- |
| 原底图保真 | 依赖 IR 完整覆盖 + Passthrough 兜底 | 原理上 100%（不动即不变） |
| 需要字符级 op 映射 | 不需要 | **必需**（`stream_op_refs` / `tj_slice`） |
| 删错字节的风险 | 不存在 | 存在，靠安全切分规避 |
| 重建不完美的风险 | **存在**，靠 SSIM 兜底 | 不存在 |
| 跨页共享 XObject | 天然解决（每页独立重绘） | **必须写时拷贝** |
| 实现复杂度 | 极高（需覆盖全部绘制原语） | 中（只管文本指令） |
| 增量微调（单页重导出） | 不支持 | 支持（这是你的核心差异点） |

> **结论**：你的「剥离去式」不是 BabelDOC 的简化版，是**另一个技术路线**。它更省、更适合在线微调，但把全部风险压在了「字符级指令映射」这一件事上 —— 也就是 Pass 2。这也解释了为什么你直觉上觉得 Pass 2 是核心。

---

## Part 3：它的 IR 长什么样（可借鉴的部分）

### 3.1 分阶段的 IR 变体（stage-typed IR）

`rust/ir/schema.dsl.rs` 用 DSL 声明了 **9 个 stage 的 DAG**：

```
Parser → ScanDetection → LayoutParser → ParagraphFinder
       → StylesAndFormulas → Translation → AddDebugInformation
       → Typesetting → Writer
```

关键在于：**每个 stage 有自己的一套类型**，同一个对象在不同 stage 是不同 struct 变体。比如 `CharacterPayload`：

```rust
enum CharacterPayload {
    SourceGlyph {          // Parser 阶段：原始字形
        cid: i64,
        decode: UnicodeDecodeStatus,
        visual_bbox: BoundingBox,
        scope: RenderScope,
        render_mode: SourceRenderMode,
        visibility: SourceVisibilitySignals,
    },
    SyntheticSpace {       // ParagraphFinder 注入的合成空格
        visual_bbox: BoundingBox,
    },
    RenderedGlyph {        // Typesetting 之后：排好的字形
        gid: i64,
        char_unicode: String,
        scope: RenderScope,
    },
}
```

而且每个字段都标了哪些 stage 读、哪些 stage 写：

```rust
#[stage(
    read = [LayoutParser, StylesAndFormulas, Translation, AddDebugInformation, Writer],
    write = [Parser, ScanDetection, ParagraphFinder, Typesetting],
)]
style: StyleId,
```

**对你的启示**：你的 `ir_{lang}.json` 只有一个形态，用 `typeset_result` 子对象挂排版结果。BabelDOC 的做法是「IR 是流水线的类型状态」，编译期就能防「在错误的阶段访问不存在的字段」。

你不需要照抄，但有个现实收益：你在 §6.4 写的「`user_edited == true` 且 `custom_font_size == true` 时严格锁定字号」这类分支，如果 IR 是阶段化的，这类条件可以从 schema 里消除。

### 3.2 `SourceVisibilitySignals`：把不可见性拆成四个正交信号

```rust
struct SourceVisibilitySignals {
    ca_zero: bool,        // ExtGState 填充/描边 alpha == 0
    white_text: bool,     // 白色文字
    clipped: bool,        // 被裁剪路径裁掉
    occluded_by_bg: bool, // 被后绘制的不透明背景遮挡
}
```

对照你的 SPEC §1.3(2)：你把「不可见」写成一个合取公式（`Tr==3` OR 透明 OR 被遮挡 → 算进 `invisible_char_count`）。BabelDOC 是**四个独立布尔量并存**，不提前合并。

**这对你更有利**：
- 你可以把它们都存进 `metrics`，让判定阈值变成配置项而不是硬编码。
- 四个信号分开存，事后调阈值不用重跑解析。
- 你现在只有一个 `invisible_char_ratio` 标量，出问题无法定位是哪一类不可见导致的误判。

### 3.3 `RenderMode` 分 8 态而不是 3 态

```rust
enum SourceRenderMode {
    Fill, Stroke, FillThenStroke, Invisible,
    FillClip, StrokeClip, FillThenStrokeClip, ClipOnly,
}
```

你 SPEC 只提了 `Tr==3` 和「排除 `Tr==7`」。BabelDOC 把 `Tr` 的 0–7 全部建了枚举，并额外区分 `ClipOnly`。

注意 `invisible_text_filter.rs:660` 这句：

```rust
|| matches!(*render_mode, SourceRenderMode::ClipOnly)
```

它把 `ClipOnly` 也当作不可见处理。**这比你 SPEC 里「排除 `Tr==7`」更彻底**：`Tr=7` 是「加到裁剪路径」，本身不绘制，确实应该算不可见 —— 但你的 SPEC 说「排除 `Tr==7`，防止把画册封面艺术字误判为隐形字」。

这里有一个需要你确认的矛盾：**`Tr=7` 到底算不算不可见？** PDF 规范里 `Tr=7` 只加进裁剪路径、不绘制像素，所以它**是**不可见的；但设计上它常被用来做「文字轮廓当裁剪框」的艺术效果，此时那片区域会被后续填充绘制，视觉上是可见的。BabelDOC 的 `ClipOnly` + 单独的 `occluded_by_bg` 判定，实际上是把这个问题拆成了两个信号分别处理。你的 SPEC 直接排除，可能漏判真正的隐形层。

### 3.4 `Character` 有 `advance` 字段

```rust
advance: f64,
```

独立存一个字符的推进宽度。这正是我上一条回复里说「你拿不到 `-Δx` 换算基准」的那个量 —— BabelDOC 在 Parser 阶段就算好存进 IR 了。

**对你的直接价值**：Pass 2 必须产出这个字段。而且它和 `visual_bbox` 是两回事（bbox 是墨迹边界，advance 是光标推进量，斜体字和连字两者差别很大）。

---

## Part 4：它怎么处理你 PRD 里最难的几件事

### 4.1 隐形层过滤（对应你的 `invisible_ocr_layer`）

`rust/pipeline_stages/src/stages/invisible_text_filter.rs`（737 行，**只干这一件事**）。

文件头注释说得很清楚：

```
//! Pre-`ParagraphFinder` filtering for duplicate `3 Tr` (`SourceRenderMode::Invisible`)
//! layers and pure-digital companion `3 Tr` retrieval/netlist overlays.
```

特点：
- 用**空间网格**（`SpatialGrid`，cell size = `max(页面长边, 100) / 64`）做候选检索，不是暴力 O(n²)。
- 区分「整层重复的 `3 Tr`」和「零散的单个 `3 Tr` 字符」，分别处理。
- 删完 `3 Tr` 之后还要**清理孤立的 `3 Tr` 空格**（第 572 行注释：`Clean up orphaned 3 Tr spaces left in runs whose non-space 3 Tr chars were deleted`）。

**你 SPEC 里没提「孤立空格清理」**。这是实测才会遇到的问题：双层 PDF 删掉隐形字符后，隐形层残留的空格仍占据推进宽度，导致复制时出现莫名空格。

### 4.2 扫描检测（对应你的 `scan_or_image`）

`stages/scan_detection.rs` 的阈值函数只有一行：

```rust
pub fn threshold(total: usize) -> (f64, f64) {
    let threshold = (0.8_f64 * total as f64).max(1.0);
    let non_scanned_threshold = total as f64 - 0.8_f64 * total as f64;
    (threshold, non_scanned_threshold)
}
```

即「≥80% 的页判为扫描 → 整本按扫描处理」。你的 SPEC 是逐页判（`max_image_coverage >= 0.70`），BabelDOC 是**文档级**判。

另外一个启发式（第 238 行）：

```rust
text_area_ratio <= 0.010 && fs_p90 <= 12.0
```

「文字总面积占页面 ≤1% 且字号 P90 ≤12pt」→ 判为扫描。这个判据很便宜，你 SPEC 里没有，可以加进 Pass 1 作为快速路径。

### 4.3 排版缩放搜索（对应你的 Pass 7 阶梯）

`stages/typesetting.rs` 第 1414 行起：

```rust
while scale >= 0.1 {
    ...
    scale -= if scale > 0.6 { 0.05 } else { 0.1 };
    if scale < 0.7 {
        // 先向下扩展
        let y = self.conflict(&b, page, exclude_para_idx, true) + 2.;
        if y < b.y { b.y = y; *expanded_box = true; }
        // 再向右扩展
        else if expand == 1 {
            let x = self.conflict(&b, page, exclude_para_idx, false) - 5.;
            if x > b.x2 { b.x2 = x; *expanded_box = true; }
        }
    }
}
```

**关键差异**：
- 它的下限是 **0.1（10%）**，你 PRD 写的是 `max(原字号 × 0.65, 6.0pt)`（≈65%）。
- 它有**两级扩展**：先向下、再向右，各只试一次。
- 它是**纯数值迭代搜索**，没有你 PRD 的「阶梯 1 压行距 → 阶梯 2 压字间距 → 阶梯 3 缩字号 → 阶梯 4 LLM 缩句」这种分层策略。

**判断**：你的阶梯策略更合理（先穷尽排版手段再动 LLM），但 0.1 的缩放下限值得注意 —— 说明真实文档里 65% 经常不够。你可以考虑把「硬下限 65%」改成「优先 65%，极端情况允许更低但标记 `WARN_HEAVY_SHRINK`」。

### 4.4 字体嵌入（对应你的 Pass 8）

`rust/writer_core/src/fonts.rs:515` 注释直接写着：

```
/// Construct the six Type0 / Identity-H objects.
```

实际构造（第 555–567 行）：

```rust
"Type"=>"Font", "Subtype"=>"CIDFontType2",
"CIDSystemInfo"=>dictionary!{"Registry"=>"Adobe","Ordering"=>"Identity","Supplement"=>0},
"BaseFont"=>..., "FontDescriptor"=>descriptor, "W"=>widths,
```

父对象：

```rust
"Type"=>"Font", "Subtype"=>"Type0", "Encoding"=>"Identity-H", "ToUnicode"=>unicode,
```

和你 PRD §6.5 完全一致（`CIDFontType2` + `Identity-H` + 强制 `/ToUnicode`）。**这一条你写对了，可以直接照做。**

`/ToUnicode` 的生成函数 `tounicode()` 有个细节值得抄：它会把连续且 Unicode 也连续的 CID 合并成 `beginbfrange`（每 100 条一批），否则写 `beginbfchar`。注释说是为了和 MuPDF 的输出对齐（`Use MuPDF's hexadecimal scalar representation, including its >FFFF destinations`）。

---

## Part 5：可以立刻用到你 PRD 里的 5 条

1. **`Character.advance` 必须进 IR**。你的 `src_bbox` 不够，`-Δx` 换算需要推进宽度，Pass 2 就要算好存下。
2. **不可见性拆成 4 个独立布尔**（`ca_zero` / `white_text` / `clipped` / `occluded_by_bg`），不要提前合并成 `invisible_char_ratio`。阈值后置。
3. **隐形层删除后要清理孤立空格**。只删字符不删空格，双层 PDF 会残留占位。
4. **`Tr=7`（`ClipOnly`）应算不可见**，但要与「被背景遮挡」分开判。你现在直接排除，可能漏判。
5. **补一条便宜的扫描判据**：`文字面积/页面面积 ≤ 1% 且字号 P90 ≤ 12pt` → 扫描页。

## Part 6：明确不该学的

| BabelDOC 做法 | 你不该学的原因 |
| --- | --- |
| 整页流重建 | 你卖的是「毫秒级单页重导出」，重建式无法增量 |
| 依赖 `Passthrough` 兜底 | 兜底意味着不可控，与你「底板 100% 无损」的验收红线冲突 |
| SSIM 事后自校验 | 这是对重建式架构的补丁，剥离去式不需要 |
| 文档级扫描判定（≥80% 页） | 你 PRD 明确要逐页分流，混装文件是核心场景 |
| Rust 重写 | 92,499 行的量级，Phase 1 用 Python 先把算法跑通 |

---

## 附：本文档的事实来源

全部结论均可复现：

```bash
git clone --depth 1 https://github.com/funstory-ai/BabelDOC.git /tmp/bdoc
cd /tmp/bdoc
sed -n '1,60p' pyproject.toml                     # 依赖清单，无 pikepdf/pypdfium2
grep -rn "op_index\|tj_slice\|stream_op" rust/    # 零命中
grep -n "Passthrough" rust/ir/src/graphic_ops.rs  # 第 377 行
sed -n '950,960p' rust/writer_core/src/pdf.rs     # 整页 Contents 替换
sed -n '505,570p' rust/writer_core/src/fonts.rs   # Type0/Identity-H/ToUnicode
sed -n '1400,1470p' rust/pipeline_stages/src/stages/typesetting.rs  # 缩放搜索
```
