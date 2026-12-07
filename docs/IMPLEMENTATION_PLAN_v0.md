# FidelPDF 实现思路总览（v0 施工版）

> 本文把三份设计文档 + 两轮实测结论，收敛成一条可执行的实现主线。
> 依据：实测报告 [EXPERIMENT_PASS2_MAPPING.md](./EXPERIMENT_PASS2_MAPPING.md)、源码研究 [REF_BABELDOC_SOURCE_STUDY.md](./REF_BABELDOC_SOURCE_STUDY.md)。

---

## 1. 一句话架构

> **保留原 PDF 的每一个字节，只精确删掉「要翻译的字」，再在原来的位置叠印译文。**

不是重建，是外科手术。

## 2. 为什么是这个路线（已被实测支持）

| 关键问题 | 实测答案 | 结论 |
| :--- | :--- | :--- |
| 字符级映射能做多准？ | 6 份原生 PDF 中位 **99.0%~100%** | 路线成立 |
| 删字后能否不破坏排版？ | 补 `-Width` 后位移 **14 → 0** | 核心技术可行 |
| 性能够不够？ | Pass 2 纯 Python **5~18 ms/页**，红线 350 ms | 余量 20 倍 |
| 共享 XObject 多不多？ | 514 个 Form 里 24 个共享，**均不含文字** | 罕见但必须处理 |
| 参考实现有没有？ | BabelDOC 走的是「整页重建」，**明确绕开了剥离** | 无直接参考，需自研 |

**BabelDOC 绕开的正是我们的核心技术。** 这不是风险，是差异化空间。

## 3. 数据流全景

```
input.pdf
   │
   ├─ Pass 0  Gatekeeper ──────── 损坏/加密 → 熔断
   │
   ├─ Pass 1  PreFlightRouter ─── 逐页体检，分三通道
   │        ├─ native_vector  → 继续
   │        ├─ bypass_clean   → 原样保留（空白/范围外）
   │        └─ bypass_visual  → 原样保留（扫描/转曲/乱码）
   │
   ├─ Pass 2  StreamAndLayoutParser ★核心★
   │        ├─ 主轨 pikepdf：内容流 → 操作符序列 + 状态栈
   │        ├─ 辅轨 PDFium：字符 + 包围盒 + 字形框
   │        ├─ 几何聚行（先分行，再行内对齐）
   │        └─ 产出：字符级映射表（含 advance）
   │
   ├─ Pass 3  BlockAndTableRebuilder ── 行 → 段，栏检测，阅读顺序
   ├─ Pass 4  ElementGuard ─────────── 公式分流 + {{KEEP_n}} 占位
   │
   └─ Pass 5  CleanBaseExtractor ★核心★
            ├─ 按映射表逐字形删除
            ├─ 每删一个 → 原位补 -Width
            ├─ 共享 XObject → 写时拷贝
            └─ 产出：clean_base.pdf（无字底板）

   ──── 汇合点：source_ref.pdf + clean_base.pdf + base_ir.json ────

   ├─ Pass 6  翻译（LLM，多语种从此派生）
   ├─ Pass 7  排版（HarfBuzz 测宽 + 阶梯缩字）
   ├─ Pass 8  字体子集化（CIDFontType2 + ToUnicode）
   └─ Pass 9  叠印回写 → output.pdf
```

## 4. 五个持久化产物

```
workspace/{job_id}/
├── source_ref.pdf     原稿只读副本（去权限锁）
├── clean_base.pdf     无字底板（共享，永不原地改）
├── base_ir.json       语种无关基准（Pass 1~5 产出）
├── ir_{lang}.json     各语种工作文件（Pass 6 派生）
└── clean_base_{lang}.pdf   [按需] 锁定状态变更时的私有底板
```

**关键设计**：`base_ir.json` 与语种解耦。新增德语只跑 Pass 6~9，不重解析。

## 5. 逐 Pass 实现要点

### Pass 0 · Gatekeeper（半天）

```
pikepdf 能否打开？ → 否 → ERR_INVALID_PDF
is_encrypted 且空密码可开？ → WARN_PERMISSION_STRIPPED，另存 source_ref.pdf
需要非空密码？ → ERR_PDF_ENCRYPTED
含 /XFA？ → WARN_XFA_UNSUPPORTED
page_count > 500？ → chunked_execution = true
```

### Pass 1 · PreFlightRouter（2~3 天）

按 `0 → 7` 短路，输出 `page_type` + `route_channel`。

**实测修正**：`Tr` 的值 PDFium **能拿到**（`FPDFTextObj_GetTextRenderMode`），但 `ExtGState.ca` **拿不到**，只能由 pikepdf 侧解释。所以这个 Pass 必须**同时开两个库**。

新增一条便宜判据（来自 BabelDOC）：
```
文字面积 / 页面面积 ≤ 1% 且 字号 P90 ≤ 12pt  →  scan_or_image
```

### Pass 2 · StreamAndLayoutParser ★（2~3 周，核心）

**这是整个项目 60% 的难度。**

#### 2.1 主轨：内容流解释器

维护一个**不可变状态链表**（不是可变字典）：

```python
@dataclass(frozen=True)
class GState:
    ctm: Matrix              # 当前变换矩阵
    fill_alpha: float        # ca
    stroke_alpha: float      # CA
    font_name: str
    font_size: float
    render_mode: int         # Tr
    fill_color: tuple        # RGB 或 CMYK
    parent: "GState | None" = None
```

三个动作：`q` 压栈 / `Q` 弹栈 / 其他改字段生成新节点。

**必须处理的坑**：

| 坑 | 处理 |
| :--- | :--- |
| `Do` 调用 Form XObject 是**隐式** `q...Q` | 必须自己压栈，否则 `Q` 找不到配对 |
| `Q` 多打 / `q` 少打 | 容错，不能崩，每页开始清空栈 |
| 文本矩阵**不在** `q/Q` 存档范围 | 只能靠 `BT` 重置，不能指望 `Q` 恢复位置 |
| `gs` 字典里没写 `ca` | 沿用当前值，**不能当 0** |

#### 2.2 辅轨：PDFium 取字符

```python
tp = page.get_textpage()
for i in range(tp.count_chars()):
    uni   = raw.FPDFText_GetUnicode(tp.raw, i)
    box   = tp.get_charbox(i)                    # 紧贴框
    size  = raw.FPDFText_GetFontSize(tp.raw, i)
    fant  = raw.FPDFText_GetFontInfo(tp.raw, i, buf, 128, byref(flags))
    rgb   = raw.FPDFText_GetFillColor(tp.raw, i, ...)
    tobj  = raw.FPDFText_GetTextObject(tp.raw, i)
    tr    = raw.FPDFTextObj_GetTextRenderMode(tobj)
```

#### 2.3 对齐算法（★ 实测修正过）

**不能全局按顺序对齐。** 漫画页实测掉到 73.6%，原因是「流顺序 ≠ 阅读顺序」。

正确做法**三步**：

1. **几何分行**：用 y 坐标把字符聚成带（band），不依赖文本内容
2. **带内对齐**：在每个带内，用 x 坐标排序后与操作符序列做顺序匹配
3. **IoU 校验**：框重叠率 < 阈值 → 判定失配

**必须容忍两种差异**（实测占全部失配的 100%）：

| 差异 | 例子 | 处理 |
| :--- | :--- | :--- |
| 连字一对多 | `ﬁ` → `f`+`i` | 1 字形 ↔ N 字符 |
| `ToUnicode` 表本身有错 | `–` 被标成 `ñ` | 容错，不报错，记 warning |

#### 2.4 产出：映射表

```python
@dataclass
class CharMap:
    char: str                    # Unicode
    src_bbox: tuple              # 视觉坐标（左上原点）
    stream_id: str               # "main" | "main/Fm0"
    op_index: int                # 第几条操作符
    elem_index: int              # TJ 数组里第几个元素
    code: int                    # 原始字符码
    advance: float               # ★ 推进宽度（pt），删除必须用
    width_raw: int               # 字体表原值（千分之一 em）
    font_key: str
```

**`advance` / `width_raw` 是新增的必需字段** —— 实测证明没有它 Pass 5 无法删除任何字形。

### Pass 3 · BlockAndTableRebuilder（1~2 周）

- 行 → 段合并（你 PRD 的 5 个条件）
- XY-Cut 分栏（垂直投影直方图）
- 表格网格识别
- 阅读顺序

**这一步永远调不完**，建议先只做段落合并 + 单栏，表格留到 v0.2。

### Pass 4 · ElementGuard（3~5 天）

- 块级公式（`Display Math`）→ 整块锁定
- 行内公式 → 剥离 + 封装私有 Form XObject
- `{{KEEP_n}}` 正则占位：URL / 邮箱 / 型号 / 认证 / 带单位量值 / 外币金额

**实测建议**：`{{KEEP_n}}` 的正则库要可配置，且**必须有测试用例集**。这是最容易被 LLM 篡改的地方。

### Pass 5 · CleanBaseExtractor ★（2 周，核心）

#### 5.1 删除算法（已验证）

```python
for ch in chars_to_delete:
    arr = ops[ch.op_index].operands[0]
    arr[ch.elem_index] = pikepdf.String("")          # 清空字形
    arr.insert(ch.elem_index + 1,
               decimal.Decimal(-ch.width_raw))        # 补 -Width
```

**三个实测教训**：

1. **数值类型**可能是 `int` 也可能是 `decimal.Decimal`。判断要用
   `isinstance(x, (int, float, decimal.Decimal))`，漏掉 `Decimal` 会算错。
2. **正负号反直觉**：`TJ` 里正数让光标**左移**，负数**右移**。推回原位要用负数。
3. **宽度表位置不同**：
   - 简单字体 → `/FirstChar` + `/Widths`
   - Type0 → `/DescendantFonts[0]` 的 `/W` + `/DW`
   读错一张表，整行位移量翻倍。

#### 5.2 写回方式

**不能只改内存**。必须：

```python
new_stream = pikepdf.unparse_content_stream(ops)
page.Contents = pdf.make_stream(new_stream)
pdf.save(out)
```

我第一次实验忘了 `unparse_content_stream`，结果「删除成功、位移 0」全是假象 —— 文件根本没变。

#### 5.3 共享 XObject 写时拷贝

实测很罕见（24/514，且不含文字），但**必须实现**，因为一旦命中会毁掉所有引用页。

策略：遇到被 >1 页引用的 Form 且需要删字 → 深拷贝为当前页私有副本再动。**不需要引用计数**，直接「只要共享就拷贝」。

#### 5.4 验证手段（关键）

用 PDFium 做自动化回归：

```python
before = [(char, charbox_x) for each char]
after  = same
# 按文本内容对齐（不能用索引！索引会因删字错位）
# 断言：所有未删除字符的 x 坐标差 < 0.05pt
```

这是我验证 `-Δx` 归零用的方法，**应该固化成 CI 测试**。
