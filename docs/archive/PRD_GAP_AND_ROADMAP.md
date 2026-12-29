# FidelPDF PRD 差距审计与待办演进清单（Gap Analysis & Roadmap）

> 本文档逐条对照 [ENGINE_PRD_v1.md](./ENGINE_PRD_v1.md)（v1.2）、[SPEC_PREFLIGHT_AND_IR.md](./SPEC_PREFLIGHT_AND_IR.md)（v1.2）及 [REQUIREMENTS_AND_STRATEGY.md](./REQUIREMENTS_AND_STRATEGY.md)（v2.1），结合当前代码库实现现状（详见 [DESIGN_SPEC.md](./DESIGN_SPEC.md)），梳理**超前交付项、Phase 1 未闭合待做项、Phase 2 视觉深水区待做项、以及 Phase 3 SaaS 商业化待做项**。

---

## 一、总体对齐度与超前交付成果

| 领域 | PRD 规划阶段 | 当前代码实际状态 |
| :--- | :---: | :--- |
| Pass 0 准入 / 解权限锁 / `/XFA` 检测 / 书签提取 | Phase 1 | **已完成**（`pass0_gatekeeper.py`） |
| Pass 1 0~7 级短路分诊 + 两层高风险字体审计 | Phase 1 | **已完成**（`pass1_preflight.py`） |
| Pass 2 双轨映射 + `-Width` 切分 + 假粗体/下划线置空 + CoW XObject | Phase 1 | **已完成**（`pass2_parser.py` / `pass5_clean_base.py`，下划线清理属超出 PRD 的实战强化） |
| Pass 3 多栏 XY-Cut + 表格网格 + `flow_link` 跨页合句 | Phase 1 | **已完成**（`pass3_layout.py`） |
| **PP-DocLayoutV3 视觉融合 & RapidOCR 扫描件/内嵌图重绘通道** | **原定 Phase 2** | **已提前落地核心 CPU 版**（`ocr_inpaint` 通道、手写签名锁定、填空横线桥接、照片避障） |
| Pass 4 公式分流 + `KEEP` 占位 + Pass 6 术语/分批/数字校验 | Phase 1 | **已完成**（增加字符预算分批、二分拆批、多语种数字等价与软回退保护） |
| Pass 7/8/9 HarfBuzz 排版 + `CIDFontType2` + `/ToUnicode` + 三模态 | Phase 1 | **核心已完成**（新增多脚本舒适行距、左向借宽、安全向上收紧、自动化 `fidelpdf qa`） |

---

## 二、Phase 1 PRD 待完成项目清单（Backlog）

按影响面与实现紧迫度排列，以下条目在原 PRD 文档中明确提出，但在当前代码中仍为部分实现或空白：

### P0 — 建议优先补齐（工程交付与大文件/多模态核心）

| 编号 | PRD 来源 | 待做功能点 | 代码现状与缺口 | 改造落点与工作量估算 |
| :---: | :--- | :--- | :--- | :--- |
| **G1** | PRD §6.5 / §9.2 | **`dual_side` / `dual_alt` 页内链接与目标页码重映射** | **已完成**：`pass9_writer.py` `_remap_annots` 支持右栏 `/Rect` 平移 `+vw` 并重写内部 `/Dest`、`/GoTo` 目标页索引。 | 已闭环（`pass9_writer.py`） |
| **G2** | PRD §8 / SPEC §1.2 | **超大文件（`> 500 页`）分片流式执行与内存回收** | **已完成**：`pipeline.py` 按 `batch_size=20` 分批解析并立即释放 `pil_img`/`vis_regions`，`pass5_clean_base.py` 每 20 个 OCR 页强制 `gc.collect()`。 | 已闭环（`pipeline.py` / `pass5_clean_base.py`） |
| **G3** | PRD §7.3 | **前端微调台补全高阶交互** | **已完成**：已补全左侧 `PDF.js` 渐进矢量渲染与离线 PNG 回退、工作台 UI/UX 视觉重构（拖拽上传区/3px 进度条/呼吸灯/吸顶栏头/磨砂抽屉）、8 控制点缩放、9 语种、恢复自动缩放、预警跳转与单页重译按钮。 | 已闭环（`index.html`） |
| **G4** | PRD §9.2 | **高难度 Golden 样本基准门禁与耗时/体积比 CI 断言** | **已完成**：`qa_gate.py` / `cli.py` 落地 `size_ratio`、`parse_seconds` 与 `parse_sec_per_page` 遥测及 `--max-size-ratio`/`--max-parse-sec-per-page` 严格门禁，新增 `tests/test_golden_benchmark.py` 6 场景合成 Golden 回归基准。 | 已闭环（`qa_gate.py` / `cli.py` / `test_golden_benchmark.py`） |

### P1 — 体验精修与小语种边界补齐

| 编号 | PRD 来源 | 待做功能点 | 代码现状与缺口 | 改造落点 |
| :---: | :--- | :--- | :--- | :--- |
| **G5** | SPEC §2.3 | **行内混排富文本 `BlockIR.spans` 渲染与多色切换** | **已完成**：`pass3` 采集多样式子段（单一样式保持 `[]`），`pass6` `<sN>` 透传与独立 `|sp` 缓存、`pass7/9` 逐段切换粗斜字体子集与多色 `rg`/`k` 及前端 `.dst-text-preview` 多样式渲染全链路贯通。 | 已闭环（`pass3` / `pass6` / `pass7` / `pass9` / `index.html`） |
| **G6** | PRD §6.4 / §7.3 | **全书术语表 UI 编辑与局部重排连动** | **已完成**：新增 `GET / PUT /api/v1/jobs/{job_id}/glossary?lang=`，前端配备侧边「术语表」抽屉可增删保存并配合单页/全书重译生效。 | 已闭环（`server/app.py` / `index.html`） |
| **G7** | PRD §6.5 / SPEC §2.3 | **竖排日/韩/繁中版面处理 (`writing_mode="vertical"`)** | **已完成**：`pass3` 解锁竖排 CJK 正文列并按从右向左排阅读序（保持非 CJK 旋转边栏锁定），`pass7/9` 支持 CJK 直排从右向左列写与译拉丁文自动 `90°` 顺时针无溢出横排。 | 已闭环（`pass3` / `pass7` / `pass9`） |
| **G8** | PRD §6.5 | **单页级矢量旋转区块 (`BlockIR.rotation != 0`) 回写验证** | **已完成**：`pass9_writer.py` 修复斜排多行文本按旋转基线法向推进并补充 `rotation=45` 多行回写单测。 | 已闭环（`pass9_writer.py`） |

---

## 三、Phase 2（视觉图文深水区）待做项目清单

虽然当前已提前交付 `PP-DocLayoutV3` 与 `RapidOCR + OpenCV` 实色/TELEA 修图，距离 MRD & PRD 中 Phase 2 的**高复杂画册/红章/拍照件全能级交付**，以下能力仍待接入：

1. **`LaMa`（Apache-2.0）深度学习背景修复接入**
   - 现状：**可插拔架构已落地**（`vision/lama_inpainter.py` 支持通过 `FIDELPDF_LAMA_ONNX_PATH` 惰性加载本地 CPU ONNX 修复 `bg_frac < 0.30` 复杂底纹，未配置权重时无缝回退 `cv2.INPAINT_TELEA`；后续可在云端接入 Serverless GPU 加速）。
2. **红章 / 骑缝章 / 手写批注顶层前景蒙版（`PageIR.foreground_overlays`）**
   - 现状：**已完成**（`extract_red_seal_overlay` 同时支持全圆公章与贴近左/右页边的**半圆形骑缝章**提取，`erase_red_seal_from_raster` 清理底图 + Pass 9 `/SMask` 顶层回盖“红章压译文”，并与手写签名自动锁定协同）。
3. **手机拍照四点透视矫正、轻度纠偏与阴影均衡**
   - 现状：**已完成**（`dewarp_photo_quad` + `preprocess_photo_image` 已实现梯形纸面四点透视拉正、`[-12°, +12°]` 倾角纠偏、LAB `L` 通道光照均衡及干净扫描件 `<2ms` 直通快路径）。
4. **漫画 / 设定集气泡识别与拟声词嵌字**
   - 需求来源：[REQUIREMENTS_AND_STRATEGY.md](./REQUIREMENTS_AND_STRATEGY.md) §2 场景 2，需定制气泡分割与手写体/美术字渲染策略。

---

## 四、Phase 3（SaaS 商业化上线）待做项目清单

1. **云端异步任务集群**：接入 Redis 任务队列与独立 Worker，替换当前单机内存 `asyncio` SSE；为重度 `LaMa` 页接 Serverless GPU。
2. **前 3 页免费预览钩子 & 混合计费**：上传后前 3 页高清渲染开放微调，第 4 页起遮罩解锁；点数包 + 订阅制 + Stripe / 微信支付宝收银台。
3. **企业安全与隐私**：**本地历史任务管理、`DELETE /api/v1/jobs/{job_id}` 立即物理粉碎与 24 小时 TTL 自动定时销毁（`cleanup_expired_workspaces`）已落地**；多租户用户鉴权与企业私有云术语库管理待云端版接入。

---

## 五、工程演进近期优先计划（解决长尾 PDF 质量与可维护性）

> 聚焦“每换一份真实 PDF 就暴露新问题”的长尾瓶颈，将当前纯合成回归与零散启发式修补升级为**真实语料门禁 + 分层求解 + 人机协同自愈**体系。

| 编号 | 优先级 | 工程事项 | 核心目标 |
| :---: | :---: | :--- | :--- |
| **E1** | **P0** | **真实语料回归集 + 一键 A/B 评测与单页诊断包** | 打破修 A 伤 B，为默认切换 `global` 提供客观依据 |
| **E2** | **P1** | **收敛 Pass 7 双轨，瘦身解耦** | 消除 `layout_bbox` 与 `intent_bbox` 互相牵制 |
| **E3** | **P1** | **打通工作台人机协同闭环 + 运行时 QA 自愈降级** | 用 5% 人工微调与自动降级兜住最后 5% 长尾 |
| **E4** | **P2** | **生产化健壮性与核心场景聚焦** | 断点续跑与并发兜底，停止无边界堆几何规则 |

### E1（P0）：真实语料回归集 + 一键 A/B 评测与单页诊断包

- **背景与目标**：当前 [tests/test_golden_benchmark.py](../tests/test_golden_benchmark.py) 仅覆盖 6 个手写合成场景，无法反映 Word/WPS/LaTeX/InDesign/扫描件等真实长尾版面的复杂指令组合。
- **落点与做法**：
  1. **本地私有回归语料集**（不入 Git）：沉淀 15～30 份真实长尾 PDF（每份抽 1～3 个代表页），覆盖复杂合并单元格/检验报告、双栏学术论文、财报数字表、外贸画册、扫描红章、多语种竖排。
  2. **一键批量 A/B 评测脚本**：批量运行对比，输出 `qa_gate` 指标 Diff 表（`ghost`/`overlap`/`oob`/`overflow`/`fallback`/`group_scale_variance`）+「原页 vs 旧版 vs 新版」并排视觉对比 HTML，直接支撑 `FIDELPDF_LAYOUT_ENGINE=legacy` 与 `global` 的 A/B 评测。
  3. **单页 Debug Bundle 导出**：支持针对异常页一键导出「单页 PDF + IR JSON + 叠加 `src_bbox`/`layout_bbox`/`table_grid` 可视化图」，1 分钟归因到具体 Pass（Pass 2/3/6/7/9），避免在下游打补丁掩盖上游缺陷。
- **验收标准**：作为默认切换 `FIDELPDF_LAYOUT_ENGINE=global` 及后续 Pass 改动的前置门禁，确保修好新样本的同时**零旧样本退化**。

### E2（P1）：收敛 Pass 7 双轨，瘦身解耦

- **背景与目标**：目前 [pass7_typesetter.py](../src/fidelpdf/passes/pass7_typesetter.py)（~1650 行）与 `src/fidelpdf/layout/` 双轨并存，逐块贪心扩框改写的 `layout_bbox` 与全局求解器依赖的 `intent_bbox` 互相牵制，维护复杂度高。
- **落点与做法**：待 E1 的 A/B 基准达标后将默认引擎切换为 `global`；把 Pass 7 拆分为「测量/换行」「避障」「全局求解提交」三层清晰接口，逐步清理被全局求解覆盖的冗余启发式分支。
- **验收标准**：`global` 默认开启状态下通过全量单测与 E1 真实语料门禁，无双轨状态冲突。

### E3（P1）：打通工作台人机协同闭环 + 运行时 QA 自愈降级

- **背景与目标**：纯启发式规则无法覆盖 100% 奇葩 PDF，需要把“事后 QA 检测”前移为“运行时自愈”，并让前端工作台能直接消化最后 5% 长尾问题。
- **落点与做法**：
  1. **工作台闭环**：在 `static/index.html` 接入已落盘的 `BlockIR.dst_text_origin` / `llm_compressed` 压缩前后对比与一键回滚，补充 `WARN_TERM_MISS`、`WARN_FONT_SCALE_ESCAPE` 预警高亮与一键跳转定位。
  2. **运行时 QA 自愈降级**：将 `qa_gate` 的重叠、溢出、重影检测接回主链路；检测到高危页时自动触发二次压缩或更保守的擦除/布局回退，对仍无把握的块**锁定并标黄提示人工微调**，避免硬翻毁坏版面。
- **验收标准**：前端支持压缩回滚与新预警定位；高危碰撞页可自动降级，不产出不可读成品。

### E4（P2）：生产化健壮性与核心场景聚焦

- **已有基础**：大文件 `batch_size=20` 分片流式解析与 `cleanup_expired_workspaces` 24 小时 TTL 自动清理已在主链路落地。
- **待补齐项**：
  1. **任务韧性**：补充翻译任务页级断点续跑（checkpoint）、LLM 并发限流与超时降级保护，避免长文档中途失败整批重跑。
  2. **核心场景聚焦**：锁死 1～2 类主战场文档（如外贸画册/说明书、检验财报/学术论文）打透；对无框线表格、复杂图文环绕等几何规则边际收益极低的区域，优先用视觉版面与表格结构模型兜底，停止无边界堆砌几何规则。
