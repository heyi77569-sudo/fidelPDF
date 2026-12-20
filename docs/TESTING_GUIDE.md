# FidelPDF 测试流程与验收用例指南（Testing Guide）

> 本文档定义 FidelPDF 的**自动化单元测试、QA Gate 端到端质量门禁**以及**真实场景样本手工验收 Case** 与执行命令，确保每次改动可重复、可量化回归。

---

## 一、测试前置条件

1. 已激活项目虚拟环境（Windows `.venv\Scripts\` / macOS & Linux `.venv/bin/`）且安装开发与视觉可选依赖：
   ```bash
   pip install -e ".[dev,vision]"
   ```
2. 默认单元测试与 `MockTranslatorProvider` **无需外部网络和 LLM API Key**。如需用真实 LLM 跑 `qa --provider openai` 或 `translate`，请在根目录 `.env` 中配置 `FIDELPDF_API_KEY`。
3. 如仅快速验证纯原生矢量模块且希望跳过 ONNX 视觉模型加载，可临时设置环境变量：
   - PowerShell：`$env:FIDELPDF_VISION_LAYOUT="0"; $env:FIDELPDF_VISION_OCR="0"`
   - Bash：`FIDELPDF_VISION_LAYOUT=0 FIDELPDF_VISION_OCR=0 pytest -q`
   *(注意：完整验收前务必恢复默认开启状态跑通全量测试。)*

---

## 二、自动化单元测试与集成测试套件（153 个测试函数 / 161 个执行用例）

### 2.1 一键全量与分层运行命令

```bash
# 1. 运行全量单元测试与端到端集成测试（96 passed，含旋转角与 Golden 场景参数化）
pytest -q

# 2. 按模块单独运行（示例）
pytest tests/test_geometry_and_preflight.py -v
pytest tests/test_surgery_and_cow.py -v
pytest tests/test_layout_guard_translate.py -v
pytest tests/test_milestone1_pillars.py -v
pytest tests/test_milestone2_vision_fusion.py -v
pytest tests/test_milestone3_ocr_inpaint.py -v
pytest tests/test_e2e_render_and_api.py -v

# 3. 按关键词精准回归（示例：下划线 / 填空 / 多语种分批）
pytest -k "underline or fill_blank or multilang" -v
```

### 2.2 测试文件覆盖矩阵（共 13 个文件、153 个测试函数 / 161 个收集用例）

| 测试文件 | 函数 / 用例数 | 核心验证范围 |
| :--- | :---: | :--- |
| [test_geometry_and_preflight.py](../tests/test_geometry_and_preflight.py) | 8 / 11 | 0°/90°/180°/270° + CropBox 往返变换；Pass 0 损坏/加密/解权限锁/书签失败告警；Pass 1 0~7 级短路分诊、扉页稀疏文本保护与保守矩形裁剪计数；大图背景文字不误判遮挡 |
| [test_surgery_and_cow.py](../tests/test_surgery_and_cow.py) | 12 / 12 | `-Width` `TJ` 切分零偏移零 `Tr=3` 幽灵；跨页共享 `Form XObject` CoW；多语种锁定底板隔离；假粗体/双打/空心 Type3 轮廓清理；内联与超链接下划线清理并保留分割线/表框；未映射流操作符告警锁块与 45° 斜排多行回写；竖排 CJK 解锁/直排写回/译英90° 及开关回退 |
| [test_layout_guard_translate.py](../tests/test_layout_guard_translate.py) | 19 / 19 | 三栏 XY-Cut 与行同步表格；混合字号窄沟槽不粘连；公式/型号护栏与自愈；CTM 缩放字号；STIX 英语词不误判公式；右对齐真实度与水平宽约束；多脚本行距与纵向收紧；视觉宽度权重 `flow_link` 切分与字体族字宽预算；Pass 7 按页去重执行；中文数字/OCR代词等价与软回退保护；行内富文本多色 `spans`；**幻觉 `{{KEEP_n}}` 剥离、CJK+西文混排字体统一、同行弹性顺移与整行同步下推** |
| [test_milestone1_pillars.py](../tests/test_milestone1_pillars.py) | 12 | 阴影矩形转表线；德语复合词软断点；长度预算与 Tier 4 LLM 缩句；`qa_gate` CLI；横向借宽与弹性下推；填充底纹锚点与专色保真；CJK 行距放松；内嵌图 OCR 贴片擦除；透明 `ca=0` 假粗体清理 |
| [test_milestone2_vision_fusion.py](../tests/test_milestone2_vision_fusion.py) | 4 | `PP-DocLayoutV3` 真实推理、公式/图表锁块隔离、无边框表格列聚类、内嵌碎片吸收 |
| [test_milestone3_ocr_inpaint.py](../tests/test_milestone3_ocr_inpaint.py) | 18 / 18 | OCR 前景/背景色；扫描件 E2E；无梳齿交错与表单对齐；旋转行高与噪声过滤；`ocr_line_bboxes` 无涂抹表格填色；左栏不侵占头像；右框向左借宽与标题底距；字体统一；手写签名锁定；代词纠正与填空横线桥接擦除；红章顶层回盖与拍照纠偏去阴影；**半圆骑缝章提取回盖、拍照梯形四点透视矫正、可插拔 `LaMa` ONNX 与 TELEA 回退** |
| [test_e2e_render_and_api.py](../tests/test_e2e_render_and_api.py) | 12 / 12 | `mono`/`dual_side`/`dual_alt` 三模态+加密导出、非零 MediaBox 与页内 `/Link` 重映射；FastAPI 上传/SSE/IR增量更新/锁定重剥离/单页重译与术语表 CRUD；PDFium 并发渲染无崩溃；Web 端 HTML 对齐端到端；25 页分批解析与 GC 回收；`qa_gate` 体积比/耗时遥测；`PDF.js` 矢量渲染与 UI 契约；**历史任务列表/物理粉碎删除/24h TTL 自动清理与 F5 刷新状态恢复** |
| [test_golden_benchmark.py](../tests/test_golden_benchmark.py) | 3 / 8 | 6 场景 Golden 合成基准（双栏公式/表框下划线/90°非零MediaBox/跨页续段/红章扫描/倾斜阴影拍照）及 CLI `--strict` 预算门禁 |
| [test_type_scale_solver.py](../tests/test_type_scale_solver.py) | 13 / 13 | 全局字号求解：源字号 rank 聚类、分位选择与 PAVA 保序、表格数字列 `passthrough` / 离群提升 / `unify`、可读性下限、归一化幂等、`legacy/global` 引擎开关、逃逸压缩后自愈、文档级跨页一致 |
| [test_translation_quality_fixes.py](../tests/test_translation_quality_fixes.py) | 9 / 9 | Q1 CJK 断行禁则（行首标点/行尾开括号）与拉丁零回归；Q2 术语表强制校验（缺失/命中/大小写/源未命中）；Q3 上标 run 识别、`{{KEEP_n}}` 原子透传与缩放测宽 |
| [test_writeback_fixes.py](../tests/test_writeback_fixes.py) | 9 / 9 | D3 token 显式偏移（重复行/空白折叠/span 切段）；D1 真实 ascender 与基线位置；D9 压缩 prompt 框尺寸/术语/语义护栏、术语违规拒绝、压缩元数据往返；`FIDELPDF_LAYOUT_ENGINE=global` 全链路开关 |
| [test_review_fixes.py](../tests/test_review_fixes.py) | 15 / 15 | 两轮外部评审回归：上标按行检测与 rise 上限、旋转上标抬升、ASCII `%` 禁则、末行单标点悬挂、软断词偏移与真实连字符误跳、术语词边界与重译软接受、表格行高/合并单元格、同 rank 角色独立缩放、PAVA 不击穿 floor、缓存键含 token 负载 |
| [test_ab_benchmark.py](../tests/test_ab_benchmark.py) | 3 / 3 | A/B 基准：空语料优雅返回、报告/PDF/图片产出、调试叠加图渲染；输出文件名按路径哈希去重（中文同名 PDF 不再互相覆盖） |

---

## 三、自动化端到端 QA 质量门禁（`fidelpdf inspect` & `fidelpdf qa`）

```bash
# 1. 快速检查 PDF 分诊结果与逐页路由通道
fidelpdf inspect sample.pdf

# 2. 对单份 PDF 或样本目录跑完整多语种（默认 zh,de）端到端 QA 门禁
fidelpdf qa ./golden_pdfs/ --langs zh,de --max-pages 4 --provider mock --strict --json-out qa_report.json

# 3. 使用真实云端 LLM 验证某样本全书翻译与回写质量
fidelpdf qa sample.pdf --langs zh --max-pages 0 --provider openai --strict
```

**`qa_gate` 核心通过判据（全部异常指标应为 0）**：
- `total_ghost_chars == 0`：译文边界内无残留原语种幽灵字符；
- `total_layout_overlaps == 0`：排版容器框互不重叠；
- `total_rendered_collisions == 0`：实渲染译文字形彼此不碰撞（仅 `--strict` 强制失败）；
- `total_width_oob == 0`：无右侧文本溢出边界；
- `total_fallback_blocks == 0`：无因校验或超时导致的整段英文未译回退；
- `total_tofu_glyphs == 0`：`/FidelF*` 写回字形流中无 `<0000>`（`.notdef`）缺字豆腐块；
- `size_ratio` & `parse_sec_per_page`：可通过 `--max-size-ratio` / `--max-parse-sec-per-page` 在 `--strict` 下强制体积与解析速度门禁。

---

## 四、真实业务场景手工验收 Case 清单

每次发布前建议按以下 7 类代表性文档启动 `fidelpdf serve --port 8000`，在浏览器 `http://127.0.0.1:8000` 核查双栏对比与导出 PDF：

| Case | 文档类型 | 验证命令 / 操作 | 关键验收点 |
| :---: | :--- | :--- | :--- |
| **Case 1** | **双栏学术论文**（含 STIX/LaTeX 行内/块级公式） | `fidelpdf translate paper.pdf --src en --dst zh --preset academic -o paper_zh.pdf` | 块级公式原位锁定；行内公式随新词序贴回零重影；译文中文行距舒适（`>=1.45`）且段间空洞已收紧；目录可复制检索 |
| **Case 2** | **含内联下划线 / 超链接矢量文档** | `fidelpdf translate walk.pdf --src en --dst zh -o walk_zh.pdf` | 正文下划线及蓝色超链接下划线全部清除；嵌入框线/表格线完整保留 |
| **Case 3** | **表格 + 手写签名扫描件** | `fidelpdf translate permit.pdf --src en --dst zh -o permit_zh.pdf` | 表格线零灰色涂抹、表格字不下滑出框、手写签名及横线锁定保留原迹 |
| **Case 4** | **含填空横线 / `1 am` 易混扫描表单** | `fidelpdf translate form.pdf --src en --dst zh -o form_zh.pdf` | 虚线/横线填空整句连通且 `______` 保留，旧横线不贯穿中文译文；无误判未译回退 |
| **Case 5** | **带人像照栅格化简历（中译英）** | `fidelpdf translate resume.pdf --src zh --dst en -o resume_en.pdf` | 右侧窄角色栏向左借宽单行展示；信息块右界止步头像左侧不压图；分割线下方留白均匀 |
| **Case 6** | **异常准入样本**（损坏 / 密码锁 / 权限锁 / 乱码页） | `fidelpdf inspect bad.pdf` 或 API 上传 | 损坏返 HTTP 400；打开密码返 HTTP 422；仅权限锁自动剥离并正常翻译；乱码页隔离锁定不崩坏整本 |
| **Case 7** | **Web 活画布微调与三模态导出** | 工作台改字 → 拖拽框 → 锁定某块恢复原文 → 导出 | 改字调框 `<150ms` 重排；锁定块即刻还原原稿字体与底图；支持 `mono` / `dual_side` / `dual_alt` 下载 |


---

## 五、持久化译文库（`tm.sqlite`）回归与翻译质量自动评测

为避免多次回归测试重复消耗大模型 Token，CLI / `corpus_gate.py` / `ab_benchmark.py` 默认将真实模型译文持久化至 `corpus/_cache/tm.sqlite`（支持 `--tm <path|none>` 与 `--cache-mode reuse|replay|strict`）：

```bash
# 1. 首次或增量跑真实文档（已翻块/术语/目录/缩句直接复用，仅增量调 LLM）
.venv/bin/python scripts/corpus_gate.py --provider openai --max-pages 3 --cache-mode reuse

# 2. 0-Token 冻结回归（调排版/擦除/写回后复验，任何未命中直接报错拦截）
.venv/bin/python scripts/corpus_gate.py --provider openai --max-pages 3 --cache-mode replay

# 3. L2 零 Token 译文质检（回退/回显/源语残留/KEEP/数字/术语一致率/标点 + HTML 报告）
.venv/bin/python scripts/eval_translation.py --ir workspace/<job_id>/ir_zh.json

# 4. 模型/版本 A/B 横评（L1 排版 + L2 质检 + L3 分层抽样盲评 + Token 账单）
.venv/bin/python scripts/eval_translation.py --pdf corpus/01_tables_reports --lang zh --provider openai \
  --model deepseek-v4.1-flash --model-b /Users/heyi/.cache/fidelpdf_models/Qwen3-8B-MLX-4bit \
  --max-pages 3 --cache-mode reuse --judge
```
