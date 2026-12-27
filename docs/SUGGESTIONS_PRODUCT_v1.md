# FidelPDF 做好这个 PDF 产品的 8 条建议（v1）

> 依据：`src/` 全量源码（8,353 行，9 个 pass 全部有实现）+ 38 个测试全绿（`pytest -q` 8.97s）+ `workspace/_verify/` 里 5 轮真实样本 QA 报告 + `git log` 现状。
> 本文只讲「现在该动什么手」，不重复 `REQUIREMENTS_AND_STRATEGY.md` 里的市场论证。

---

## 0. 一句话结论

> 引擎骨架已经立住了（Pass 0~9 全通、IR 契约稳定、38 测试绿），**当前最大风险不是功能不够，而是「质量门禁会假通过」**——`qa_milestone4.json` 里 `passed: true`，但第 3 页仍有 6 个溢出块、全文字号被压到 51%。这正是你商业计划里要消灭的「最后 5% 排版翻车」，现在它对你的 CI 是隐形的。

---

## 1. 【P0】质量门禁必须能吃下「溢出」和「字号缩比」

### 现状证据
- `src/fidelpdf/qa_gate.py:244`：
  ```python
  passed=(tot_ghosts == 0 and tot_fb == 0 and tot_oob == 0 and tot_ren == 0)
  ```
  只判 **幽灵字符 / 翻译兜底 / 宽度越界 / 渲染字形碰撞** 四项。
- `total_overflow_blocks`（纵向溢出）和 `min_font_scale`（字号缩比）**已经算出来了，但不参与判定**。
- 实测 `workspace/_verify/qa_milestone4.json`：

  | 页 | 块数 | min_font_scale | 溢出块 | 结果 |
  |---|---|---|---|---|
  | p1 | 26 | 0.65 | 1 | 通过 |
  | p2 | 31 | 0.65 | 1 | 通过 |
  | **p3** | 36 | **0.51** | **6** | **通过** |
  | p4 | 35 | 0.65 | 0 | 通过 |

### 动作
1. 引入**文档级质量分**（0~100），四项硬指标之外加权：
   - 溢出块占比 ≤ 1% 扣分、> 5% 直接 fail；
   - `min_font_scale < 0.60` 的块数 > 0 时降级为 `needs_review`；
   - 被 Tier 4 压缩过的块（见 §2）单独计数。
2. 门禁输出三态：`deliverable` / `needs_review` / `failed`，而不是布尔 `passed`。
3. 每页给出「需人工看一眼」的块 id 列表，直接喂给画布高亮——这也是你「活画布」卖点的入口。

### 验收
`pytest tests/test_e2e_render_and_api.py` 里断言：同一份 `1.pdf` 的 QA 报告必须是 `needs_review` 而不是 `deliverable`，且 p3 的 6 个溢出块 id 全部出现在 `review_blocks` 里。

---

## 2. 【P0】把「被压缩过的文本」写进 IR，别让它静默发生

### 现状证据
- 未提交的 `pass7_typesetter.py` 新增 `_compression_is_safe()`：Tier 4 让 LLM 缩写时，只要 `{{KEEP_n}}` 占位符或数字序列变了就整段丢弃——这个防护是对的。
- 但「压缩成功」这件事**不落盘**：`blk.dst_text` 被直接覆盖，IR 里看不出这段是原文翻译还是被砍过的。

### 动作
- `BlockIR` 加 `compressed: bool = False` + `compression_ratio: float = 1.0`。
- 注意未提交的 `schema.py` 已经把 `schema_version` 从 `1.2` 抬到 `1.3`（为 M2 层级约束加的 `level: int`）。**抬版本就要付迁移成本**：`workspace/job_*/base_ir.json` 里全是 1.2 的存量，读入时要么写 `_MIGRATIONS = {"1.2": _to_1_3}`，要么明确拒绝并提示重跑 Pass 2。建议加一个 `tests/test_ir_schema_migration.py` 钉住向后兼容。
- 画布上给被压缩块加一个小标记（如右上角橙色点），用户点开能看到「原译 1.8 行 → 压缩后 1.2 行」。
- 这就是「最后一公里可微调」和竞品「一锤子盲盒」的物理差异，别浪费。

### 验收
`tests/test_milestone3_ocr_inpaint.py` 同级的 typeset 测试里断言：构造一个必然溢出的长块，跑完后 `blk.compressed is True` 且 `compression_ratio < 1.0`。

---

## 3. 【P0】README 现在带着未解决的 Git 冲突标记，先修这个

### 现状证据
```
README.md:10  <<<<<<< HEAD
README.md:16  =======
README.md:22  >>>>>>> b590872 (init)
```
且这份 README 已经在 `ef3e4fc` 里被提交了——任何人 clone 下来第一眼看到的就是冲突标记。文档导航里两套术语（`9 步编译器式流水线` vs `9 步分诊汇合流水线`、`轻量规格 v1.4` vs `架构规格 v1.2`）也需要统一到一份。

### 动作
- 保留 HEAD 侧更准确的那份（`source_ref.pdf + clean_base.pdf + base_ir.json` 派生多语种 的表述更贴近实现）。
- 顺手补三样 README 现在缺的东西：**30 秒快速开始**（`pip install -e .[dev]` + `fidelpdf inspect/translate/render` 三条命令 + 一张 before/after 截图）、**当前能力边界**（哪些场景还不行）、**协议合规声明**（pypdfium2/pikepdf/uharfbuzz/fonttools 全是 Apache/MPL/MIT，这条是 B2B 客户会问的）。

### 验收
`grep -c '<<<<<<<' README.md` 返回 0；新同事按 README 能在 5 分钟内跑出第一份译后 PDF。

---

## 4. 【P1】回归语料从「1 份 4 页」扩到「分层 20~30 份」，并接上 CI

### 现状证据
- 真实样本只有 `workspace/_verify` 里的 `1.pdf`（4 页，native_vector 路由）。
- 其余测试用的是 `tests/conftest.py` 里用 `pikepdf` 现造的 Helvetica 合成 PDF——**测不出字体子集化、CJK 塑形、扫描件路由这些真问题**。
- 仓库没有 `.github/workflows`：38 个测试只能手动跑。

### 动作
1. 语料按 `SPEC_PREFLIGHT_AND_IR.md` 的 7 条路由分层，每层至少 3 份：
   `native`（双栏论文）/ `native_mixed`（图文混排）/ `invisible_ocr`（扫描件带隐形层）/ `scan_or_curves`（转曲）/ `garbled`（三档乱码）/ `blank_bypass`（空白页）/ 跨页大表 + 红章。
2. 每份语料旁边存一份 **golden QA 基线 JSON**（就是 `qa_milestone*.json` 的格式），CI 上断言「指标不得比基线差」——比渲染图 diff 稳，也比人眼快。
3. 可选加一层 SSIM 视觉 diff（`pypdfium2` 渲染 + `numpy` 算），只对 `native` 层开，阈值 0.985。
4. CI 用 GitHub Actions，`ubuntu-latest` + `python 3.11/3.12` 矩阵，跑 `pytest -q` + `fidelpdf qa workspace/_verify/1.pdf`。注意 `onnxruntime` 那套 vision 依赖放独立 job，标 `continue-on-error`，别让主流水线被 300MB 模型拖死。

### 验收
PR 上能看到「ghost / 溢出 / 字号缩比」三项指标对比表；任何一项退化都红。

---

## 5. 【P1】分支与在改代码先收口，别让 263 行改动悬着

### 现状证据
```
 M src/fidelpdf/ir/schema.py              (+5/-1)
 M src/fidelpdf/passes/pass7_typesetter.py (+263/-6)
?? docs/PLAN_TYPESET_CONSISTENCY_v1.md
分支：main / backup-head / origin/main
```

### 动作
- 按 `PLAN_TYPESET_CONSISTENCY_v1.md` 的 M1~M6 **拆成 6 个 commit**，每个 commit 带自己的测试：
  `M1 flow_link 组内字号同步` → `M2 层级防倒挂` → `M3 全局两遍扫描 + P25` → `M4 向上探测` → `M5 Tier4 定向压缩` → `M6 下划线 + bg_color`。
- 优先级：**M1/M2 先提**（纯一致性收益、风险低），M4（向上探测）次之，**M3 的 P25 统一放最后**——它会全局动字号，见 §6。
- `backup-head` 分支合完就删，别留三个头。

### 验收
`git log --oneline -6` 能看到 6 个语义清晰的 commit；`git status` 干净。

---

## 6. 【P1】给「全局缩字」加预算，否则 M3 会和「保真」卖点对撞

### 现状证据
未提交代码里三个常量已经埋好了，但缺一个全局约束：
```python
_MIN_COMPRESSION_RATIO = 0.55   # Tier4 压缩下限
_MIN_UNIFY_RATIO       = 0.92   # 层内统一：差异 <8% 就不动
_LEVEL_MIN_RATIO       = 1.05   # 层级最小步长：标题 > 正文 > 脚注
```
`_MIN_UNIFY_RATIO` 的作用是「把同类块统一到同一字号」——**统一的方向通常是往下取**。一旦文档里有几个长块被压到 0.65，其余同类块会被拉着一起缩，整篇看起来「字变小了」。这跟「保留原版面」的定位是冲突的。

### 动作
- 加**全局缩字预算**：全文块级 `font_scale` 的中位数下降幅度 ≤ 8%，超出就回退到「只缩溢出的块，不做全局统一」。
- 给用户一个开关：`--preserve-scale`（宁可留 1 个溢出块也不缩字）vs 默认（缩字保排版）。外贸画册客户和合同客户要的答案不一样。
- `_LEVEL_MIN_RATIO = 1.05` 建议做成按文档统计自适应：先扫一遍原文的标题/正文字号分布，取实际 `p10` 比值，别硬编 1.05。

### 验收
用 `1.pdf` 跑两种模式，输出「全文中位字号变化」和「溢出块数」的 trade-off 表格，写进 `docs/PLAN_TYPESET_CONSISTENCY_v1.md` 的实测章节。

---

## 7. 【P2】吞吐：全局 PDFium 锁是隐形天花板，先量再优化

### 现状证据
- `src/fidelpdf/pdfium_guard.py` 的 `PDFIUM_LOCK` 是进程级全局锁，`pipeline.py` / `qa_gate.py` / `server/app.py` 的渲染路径全在锁内。
- LLM 侧 `LLMConfig.max_concurrency = 8`（`config.py:33`）。
- PRD 承诺 500~2000 页稳定，但**没有任何一份压测基线**。

### 动作
1. 先出基线：造 50 / 200 / 1000 页文档，记录「峰值 RSS / 总耗时 / 每页耗时分布 / LLM 调用次数」。1000 页 PDF 用 pikepdf 流式处理，别整本 `read_bytes`。
2. 拆分锁粒度：pdfium 的 page 对象不是线程安全的，但**不同 page 可以并发**（`pdfium.PdfDocument` 每线程独立打开）。做到「一页一 render，锁外做 measure/fit」。
3. 页级并行 + 断点续跑：`workspace/job_*/` 已经是天然检查点，加个 `progress.json` 记录已完成页，中断可续。

### 验收
1000 页文档在 8 核机器上，`translate` 阶段 LLM 并发打满（>6），总耗时相对串行版 ≤ 35%。

---

## 8. 【P2】商业化别先做计费，先做「一个场景的端到端样片」

### 现状证据
- HTTP 层已经完整：`POST /api/v1/jobs`（SSE 进度）→ `GET .../pages/{i}/image`（画布底图）→ `PATCH .../ir`（拖拽改框）→ `POST .../blocks/{id}/retranslate`（单块重译）→ `POST .../export`（重压 PDF）。**这条链已经是可演示的产品雏形。**
- 但缺 PRD 4.2 里的「前 3 页免费 + 第 4 页起模糊」的权限钩子、点数包、术语库——这三样在付费意愿验证之前都是成本。

### 动作
1. **只选一个场景**：外贸产品说明书/画册（MRD 里 P0 首打）。理由是它同时吃到「图内字擦除 + 爆炸图标注 + 型号保护 + 文字膨胀」四个技术差异点，一个 demo 能讲完所有护城河。
2. 做一支 **90 秒屏幕录制**：上传英文说明书 → 自动译中/德 → 打开画布拖一个标注框 → 点导出 → 对比原稿。这支视频就是你的 landing page 主视觉和销售物料。
3. 收费先用「人工交付 + 报价单」跑 10 单（`fidelpdf` CLI 本地跑，收 ¥300~800/份），确认复购率和单份工时，再决定点数包定价。**别在 0 客户时写支付回调。**
4. 术语库放在画布之后做——它是 Pro 版的功能，不是获客功能。

### 验收
10 个真实付费客户 + 每份交付工时 < 15 分钟，再启动 Phase 3 SaaS。

---

## 附：两周排期（如果只做一件，按这个顺序）

| 天 | 事项 | 对应章节 |
|---|---|---|
| D1 | 修 README 冲突 + 快速开始 | §3 |
| D1-D2 | QA 门禁三态 + 质量分 + review_blocks | §1 |
| D2-D3 | `compressed` 落 IR + 画布标记 | §2 |
| D3-D5 | 收口 263 行改动，拆 6 个 commit | §5 |
| D5-D8 | 分层语料 20 份 + golden 基线 + CI | §4 |
| D8-D10 | 全局缩字预算 + `--preserve-scale` | §6 |
| D10-D12 | 50/200/1000 页压测基线 | §7 |
| D12-D14 | 一个场景的 90 秒样片 + 报价单 | §8 |

---

## 附：不建议现在做的事

| 事项 | 为什么 |
|---|---|
| 上 Redis + Worker + Serverless GPU 集群 | 单机还没跑满，先证明 1000 页能扛住 |
| 一次性铺满 7 大场景 | 每个场景的术语库和排版预设都不同，铺开 = 7 个半成品 |
| 先接 Stripe / 微信支付 | 没有付费验证的定价都是猜的，先人工收款 |
| 引入任何 AGPL 组件（PyMuPDF/BabelDOC 等） | 商业红线已写在 `GEMINI.md`，现在的 pypdfium2 + pikepdf 组合是对的 |
| 重写 Tier 0~5 阶梯 | 阶梯的优先级排序是对的，缺的是层内统一（§6），不是重写 |
