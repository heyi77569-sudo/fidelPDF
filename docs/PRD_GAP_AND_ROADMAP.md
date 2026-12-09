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
