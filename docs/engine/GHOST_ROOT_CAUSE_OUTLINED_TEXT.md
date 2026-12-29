# 汉字叠英文（重影）根因分析与通用解法

样本：`corpus/01_tables_reports/google_org_impact_report_2025_en.pdf` → 第 3 页（Letter from leadership）
运行：工作台双栏右栏（`variant=base` 底图 + 中文 HTML 覆盖层）

## 1. 现象

中文正文整段压在英文原文上，英文没有被擦掉；标题 `Letter from leadership` 与蓝色导语段却被正常擦除。
文本层指标显示"干净"，画面却是满页英文——**指标与画面不一致，说明度量口径错了**。

## 2. 实测证据（page 3，index=2）

页面算子构成（`pikepdf.parse_content_stream`）：

| 信号 | 数值 | 含义 |
|---|---|---|
| `m` / `h`（子路径起止/闭合） | **6093 / 6093** | 6093 个独立轮廓 = 字形轮廓 |
| `c` / `l`（曲线/直线） | 34312 / 15386 | 字形由贝塞尔曲线描出 |
| `f`（填充） | **8** | 6093 个子路径合成 8 条巨型复合路径按颜色批量填充 |
| `TJ`（文本算子） | 60 | 覆盖全部 2469 个字符 |
| 页面字体 | 1 个：`/T3_0`（Type3，182 个字形） | **CharProcs 全部只有 `d1` 度量、0 个绘制算子** |

三个决定性实验：

1. **删掉全部 60 个文本算子** → 文本层 3028 字符 → 0，但渲染 PNG 的 SHA 与原稿**逐字节相同**
   （`4db1c1806bcea0f8`）。⇒ 文本层对画面**零贡献**，它只是给复制/搜索/无障碍用的隐形层。
2. **只把 8 个 `f` 改成 `n`**（不动任何文本算子） → 全部英文正文消失，只剩人物照片
   （`41b66e87e40257e7`）。⇒ 可见文字 100% 是矢量轮廓墨水。
3. **按块擦子路径**（PoC：`scripts/probe_outlined_text.py`） → 删除 6084 / 保留 9 / 混合复合路径 2，
   正文英文全部消失、照片保留、锁定块页码 `02` 保留（`fe2722dcbb64550c`）。⇒ 通用解法可行且无损。

因果链：**轮廓化正文 + 隐形文本层** → Pass 5 的逐字形 TJ 手术只拆掉了那层隐形文字 →
底图英文原封不动 → Pass 9 把中文画在同一位置 → 重影。

## 3. 为什么现有护栏三处全部漏判

1. **Pass 1 `outlined_curves` 门（`pass1_preflight.py:642`）**要求 `visible_non_ws < 15`。
   隐形文本层照样被 PDFium 计数，本页 `visible_non_ws = 2469`，条件永远不成立 → 直接判成 `native_mixed / native_vector`。
   该阈值隐含假设"文本层 = 可见文字"，而这恰好是这类 PDF 不成立的假设。
2. **`glyph_like_path_count` 只数到 1**。它按 paint 算子聚合路径包围盒（`_scan_text_clip_regions`），
   而这类 PDF 把 6093 个字形塞进 8 次填充里 → 每个"路径"的 bbox 是整栏文字，不具字形尺寸 →
   `_cluster_glyph_paths` 拿不到行带 → 阈值 `>= 200` 永不触发。**必须下沉到子路径（`m…h`）粒度**。
3. **QA 门禁对重影失明**。`qa_gate._count_ghost_chars` 也只看文本层 charbox：本页 clean base 残留 4 字符、
   ghost=2，判"通过"；`corpus/known_issues.json` 里该文档 `ghost: 4` 同样是假绿灯。
   （Pass 5 已有 `_has_hollow_type3_font()` 能识别 Figma/Canva 空心 Type3，但它只服务 faux-bold 判定，不参与擦除决策。）

## 4. 通用解决办法（三层，缺一不可）

判定原则：**"擦除动作是否真的改变了画面"必须由画面证明，不能由文本层证明。**

### 4.1 检测层 —— 新增 `artwork_encoded_text` 信号（Pass 1）

按代价从低到高，任一命中即标记该页文字为"美术品文字"：

1. **空心字体探针**（纯结构，微秒级）：页面字体中存在 Type3，且 `CharProcs` 采样若干字形
   后绘制算子集合为空（只有 `d0/d1`）→ 文本层不可见。已有 `_has_hollow_type3_font()`，提升为 Pass 1 指标。
2. **子路径密度比**（纯结构，一次流扫描）：把 `m…h` 切成子路径，逐个经 CTM 变换后按字形尺寸筛
   （`h ≤ 2×fs`、`w ≤ 6×fs`、面积 < 文本行高的框），统计 `glyph_like_subpaths / visible_text_chars`。
   比值 > 1.2 且子路径数 > 200 → 轮廓正文。本页 = 6093/2469 ≈ 2.5。
3. **画面贡献度自检**（一次渲染，最可靠）：同一页渲染两版——原样 vs 去掉全部 `TJ/Tj/'/"`。
   若两版像素差 ≈ 0（本页严格为 0），文本层对画面无贡献，**禁止走 native 擦除通道**，
   无论文本层有多少字符。这条同时能挡住"文字画在注释外观 / OCG / 嵌套 Form"这一整类同型故障。

### 4.2 擦除层 —— Pass 5 增加路径墨水擦除（主方案，无损）

保留 native 通道（文本层质量好于 OCR，字体可选、文件不膨胀），在 `strip_page_in_pdf()` 里追加一步：

- 遍历 main stream 与递归 Form，按子路径维护 bbox（沿用 `Matrix` + `pdf_to_visual_bbox`，含 `q/Q/cm` 栈）。
- 子路径中心落入**未锁定块** `src_bbox` → 丢弃；落入锁定块/图/表线/印章区 → 保留。
- 一条复合路径里既有待擦又有须留时（本页 2 条）→ **拆开重发**：先输出保留子路径的构造算子，再发同一个 paint 算子。
- 整条填充都在擦除区 → paint 改写成 `n`（沿用 faux-bold 已有的 neutralize 机制，天然保持 `W` 裁剪链不被破坏）。
- 保护清单：`re` 画的底色块/分隔线、`sh` 渐变、图像 `Do`、`gs` 状态、裁剪路径 `W/W*`；
  擦除后若块内仍残留大面积墨（阈值判定）→ 回落到 4.3。
- 与现有逐字形 TJ 手术**叠加执行**：文本层删干净（无障碍/复制不应留下英文），轮廓墨也删干净（画面）。

PoC 已验证：`python scripts/probe_outlined_text.py <src.pdf> <out.pdf> <ir.json> <page_index>`
→ 第 3 页 6084 子路径擦除、9 保留、页码 `02` 与照片无损。

### 4.3 验收层 —— 像素级重影门禁（把假绿灯改成真红灯）

- 新增 `artwork_ghost_blocks`：对每个未锁定块，比较 **source 与 clean_base 同块区域栅格**
  （scale≥2、非白像素计数 / 差分），残留墨比例 > 阈值即记 1 个重影块。
- 新增页级守卫：`text_ink_contribution ≈ 0` 且该页被判 `native_vector` → 直接 FAIL（防止"擦了个寂寞"）。
- `corpus/known_issues.json` 的 `ghost` 基线在像素口径下重算；该文档 4 → 实际数十至上百。
- 导出前对**成品 PDF**（不只是 clean base）再跑一次块级差分，把 Pass 9 叠字也覆盖进去。

### 4.4 兜底层 —— 擦不动就换通道

无法安全拆分子路径（如轮廓与插图共用一条不可分复合路径、或 `sh` 填充）→
把该页改判 `ocr_inpainted`（渲染 → LaMa/inpaint 擦字 → 整页栅格 → Pass 9 重排），
或最保守 `bypass_clean`（保留原样、列入报告）。宁可漏译一页，不可交付重影一页。

## 5. 影响面与实施顺序

- 本档真正命中 **64 / 66 页**：除第 63、65 页已走 `ocr_inpainted` 外，其余 64 个 `native_vector` 页全部是轮廓正文。其中 8 页（3、5、6、7、15、27、39、51）轮廓在 main 流，**55 页轮廓在 Form XObject 内**（如 p10 main 只有 8 个算子调 `/Fm0 Do`，`/Fm0` 带 3079 条子路径），另有第 4 页 main 仅 74 条子路径、31 字——后两类在首版只查 main 时被漏掉。全部 66 页均带空心 Type3。
- 这一类不是个例：**Figma / Canva / Illustrator / InDesign"归档"导出、Chrome 打印为 PDF、
  PPT 文字转轮廓**都会产出"轮廓文字 + 隐形文本层"，商用宣传册与年报是重灾区。
- 落地顺序（每步可独立灰度）：
  1. 4.3 像素门禁先上（纯观测，立刻让所有同类文档现形，不再污染基线）；
  2. 4.1 检测信号 + 路由标记（先只打 warning，不改行为）；
  3. 4.2 路径擦除（`FIDELPDF_OUTLINED_ERASE=off|on` 灰度，跑 corpus_gate 看碰撞/越界不回退）；
  4. 4.4 兜底通道接入。

## 6. 复现命令

```bash
.venv/bin/fidelpdf translate corpus/01_tables_reports/google_org_impact_report_2025_en.pdf \
  --pages 3 --dst zh --keep-artifacts /tmp/ghost --output /tmp/ghost/out.pdf
.venv/bin/python scripts/probe_outlined_text.py \
  /tmp/ghost/source_ref.pdf /tmp/ghost/poc_clean.pdf /tmp/ghost/base_ir.json 2
```

证据图：`/tmp/fidelpdf-run/ghost/img/{source_p3,clean_p3,chk_nopaint,poc_clean_p3}.png`
（`clean_p3.png` = 当前 Pass 5 产物，英文仍在；`poc_clean_p3.png` = 路径擦除后，只剩照片与页码。）

## 7. 无损性与边界（已实测）

- 第 3 页擦除后 PNG `fe2722dcbb64550c`：正文英文 0 残留，人物照片（`/Im0` 图像 XObject，非路径）与锁定页码 `02` 原样保留。
- 未轮廓化的页（如 Contents）扫描结果 `subpaths=0 / hollow=[]` → 擦除器天然空转，**不会误伤普通矢量页**。
- 集成时的三条硬约束：
  1. 仅对 4.1 判定为 `artwork_encoded_text` 的页启用路径擦除；普通页维持现有 TJ 手术。
  2. **纯 `re` 矩形子路径默认保留**（表格底纹、色块、分隔线常以矩形绘制），只有贝塞尔轮廓才当字形。
  3. PoC 里的"整批删文本算子"只为对照实验；正式实现必须继续走 Pass 5 的**逐字形** TJ 手术，
     否则会连带删掉锁定块（页码、图注）的可复制文本。

## 8. 当前可立即使用的绕行方案

在 Pass 1/5 未改造前，对已命中的 8 页（1-based：3、5、6、7、15、27、39、51）：
用本脚本产出擦好墨水的底图页，替换 `clean_base.pdf` 中对应页对象后再导出；
或把这批页强制走 `ocr_inpainted` 通道（栅格重排，代价是文件变大、失去矢量清晰度）。

## 9. 已实现（2026-12-19，第二轮修复后）

> 第一轮只实现了「main 流直画轮廓」的擦除，并据此声称「命中 8/66 页、已修复」。该结论是漏检造成的，已作废；
> 下面的数字与机制均来自第二轮修复后的实测。第一轮遗留缺陷（Form 盲区、状态机、像素口径）逐条列出。

### 9.1 检测：扫整个 Do 可达流图 + 字体/渲染模式信号

`inspect_page_ink(page, page_ir)` 沿 `Do` 递归收集 main 与所有 Form XObject（每处调用各自累计 CTM，含
`q/Q/cm` 与 Form `/Matrix`）：
- **子路径密度**：累加各流子路径数 `≥ 30` 且 `≥ 0.5 × 正文字符`；
- **非绘制文本信号**（两半缺一不可）：流内 `Tj/TJ/'/"` 处于**空心 Type3**（`CharProcs` 无任何绘制算子）
  或 **`Tr 3`/`Tr 7`** 之下。仅靠密度会把带复杂矢量图的普通正文页当轮廓页。
- 字体表取**每个流自己的 `/Resources`**（缺省继承调用方）：p10 的 `/T3_0` 挂在 `/Fm0` 里，page 级没有 `/Font`。

结果：**64/64 native_vector 页全部被判为候选且被擦净（gate=ok）**；`ocr_inpainted` 的 63、65 两页不动。
合计扫描 140,157 条子路径、擦除 116,736 条。

### 9.2 擦除：状态机按 PDF 规范重写

| 缺陷 | 修复 |
|---|---|
| `n` 不在 `_PAINT_OPS` → `W n` 不 flush、faux-bold 的 `n` 也不 flush | `n` 加入；所有 paint 算子都会收口并清 `pending` |
| `W/W*` 只保护 `pending[-1]` | `W/W*` 把**已累积全部子路径**标为 clip，且到下一个 paint 前的新子路径也标记 |
| 开放子路径遇新 `m`/`re` 不切分 | 遇 `m`/`re` 先 `close_sub`；`re` 自身即完整子路径，立即关闭 |
| `void()` 把 `m…l` 中间的状态算子一并删掉 | 只记录并 void **几何构造算子** `m/l/c/v/y/h/re` 的下标；颜色、alpha、状态算子永不删 |
| `/Im0`(Image) 也送进 `parse_content_stream` 抛错被吞 | `collect_streams` 只打开 `Subtype == /Form`；图像根本不入队 |
| 共享 Form 即使 `dropped==0` 也被 COW 克隆 | 先重写判定，仅当 `s.dropped>0` 才向 `resolve_writable` 要可写流 |
| `mixed_paths` 用累计总数 | 改为本轮组内 `dropped>0 且 kept>0` 计数 |
| （第一轮漏掉的）整页底色面板被当字形擦掉 | **字形尺寸门**：子路径包围盒须 ≤ 3.5×块字号，才允许按中心命中；p13/p25/p37/p49 的整页蓝/绿/黄面板是压在正文块下的 `0 0 612 792` 多边形，只按中心会全部被擦（首版 p13 成了白底），现在保留 |

### 9.3 像素门禁：逐块；失败自动回退光栅

- `ink_erase_gate_pages` 对每个候选页逐**块**比较 source 与 clean_base 栅格（scale 2、灰阶差 >24 记 changed）：
  - 只有 `source_ink ≥ 64px` 的块参与判定；`changed_ratio < 1%` 的块进入 `stalled_blocks`；
  - **页面通过条件：`stalled_blocks` 为空**，不再用页面平均（旧口径下混合页里真字体标题被擦就能把 1% 门槛抬过，掩盖正文轮廓未动）；
  - `changed_ratio`/`residual_ratio` 仍作为页面汇总遥测保留，但**不参与判定**（白字压照片的 p5 `residual_ratio=1.14` 却擦除正确，单看暗色墨比会误杀）。
- `gate=fail` → `_raster_fallback_pages`：把该页 `render(scale=2) → preprocess_photo_image → inpaint_page_image → replace_page_with_raster_image`，
  `route_channel` 置 `ocr_inpainted`、`outlined_ink.gate="fallback_raster"`，并在 `runtime_warnings` 去掉 `WARN_OUTLINED_INK_RESIDUAL`；
  未通过前先记 `WARN_OUTLINED_INK_RESIDUAL`。页面几何同步归一化为视觉坐标（rotation 0）。
- `rebuild_single_page_base`（改锁时单页重建）也接上：记录 stats、对该页单跑门禁、失败同样回退。
- `except` 分支统一 `log.warning`，无静默；删除未用 `_Path` 导入；整本文档只打开 source/clean 各一次。
- `QA` 接入：`qa_gate.evaluate_rendered_pdf` 新增 `PageQAMetrics.ink_stalled_blocks/ink_blocks_checked`、
  `DocQAReport.total_ink_stalled_blocks/ink_stalled_pages`；`passed` 增加 `all(ink_stalled_blocks == 0)` 一票否决。
  `scripts/corpus_gate.py` 的 `_doc_defects` 读取 `total_ink_stalled_blocks`，>0 直接失败（不再只数文本层 ghost）。
- 前端 `annotateInk` 每次先复位为 `P{n}` 并移除 class/title，再按 `gate=fail / fallback_raster / ok` 重写，不会残留旧文案。

### 9.4 环境变量与遥测

- `FIDELPDF_OUTLINED_ERASE=0` 关闭检测+擦除；`FIDELPDF_OUTLINED_GATE=0` 关闭像素门禁（此时不跑回退）。
- `OutlinedInkReport`：`streams/subpaths/dropped/kept/mixed_paths/kept_rect/kept_clip/changed_ratio/residual_ratio/blocks_total/blocks_evaluated/stalled_blocks/stalled_share/gate/fallback`。
- 右栏页徽标：`P{n}`（无报告）→ 绿（已擦）→ 红 `P{n} 重影残留`（fail）→ `P{n} 已转光栅`（fallback_raster，绿色）。

### 9.5 实测（第二轮）

- **全文档（66 页）**：`channels = {native_vector: 64, ocr_inpainted: 2}`；64 个 native 页全部有报告、`gate=ok`、
  `stalled_blocks=0`；合计 140,157 子路径 / 擦 116,736 / 留 23,421。逐页 changed_ratio 0.155–0.254（旧版 8 页 0.17–0.24 同量级）。
- **原漏检页**（10、13、22、34、48、66 等）clean_base 与 source 渲染 diff bbox 非空（确实擦掉）；p13/p25/p37/p49
  的整页色板/彩色面板保留（肉眼拼图核过 p13 蓝、p25 绿、p37 黄、p49 蓝底与头像、页码、弧线装饰都在）。
- **原 8 页**（第二轮口径，含字形尺寸门后）：p3 6086/6093、p5 260/267、p6 1201/1292、p7 3540/3637、
  p15 1041/1340、p27 1129/1428、p39 708/1046、p51 841/1144，均 `gate=ok`（保留数上升是背景/装饰不再被误当字形，属正确保护）。
- **成品端到端**：`job_a1023a5068` 重跑 Pass 5（27s），重新导出 66 页 9.3 MB（旧 21 MB——大面积轮廓墨被去掉）。
  QA 对 p3/p10/p13/p22/p34/p48 抽查：`ink_stalled_blocks=0`；但报告仍有 `ghost_chars=3`（p3 的 `T/w`、p34 的 `w`）
  与 `rendered_glyph_collisions=2`（中文「全」/「预」与残留 `T/w` 字形框重叠）→ `passed=False`。
  `T/w` 是 Pass 2 没给空心文本层某些字符登记删除的旧账，**不是叠字根因**（空心 Type3 无绘制），但说明文本层 ghost 口径仍不干净，留待下一轮。
- **测试**：`tests/test_outlined_ink.py` 16 条（检测双信号、Form 递归+自有空心字体、Tr3、`n`、复合裁剪、新 m/re、
  颜色算子保留、Image XObject、无 drop 不 COW、cm 复合、大背景保留、Pass5 报告、回退栅格、逐块门禁、QA 集成）。
  全量 `pytest -q`：**231 passed**。

### 9.6 仍未做

- `corpus/known_issues.json` 的 `ghost` 等基线尚未按新口径重算；
- `scripts/probe_outlined_text.py` 仍是第一轮原型（只支持 main 流单页），与正式实现不同步；
- 空心文本层里少数未登记的 `T/w` 字符（text ghost 3）待 Pass 2 清理；
