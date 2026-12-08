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
| **G1** | PRD §6.5 / §9.2 | **`dual_side` / `dual_alt` 页内链接与目标页码重映射** | `pass9_writer.py` 目前已对 `outlines` 做了 `page_multiplier=2` 映射；但页面 `/Annots` 内的 `/Link` 跳转（`/GoTo`、`/Dest` 目标页索引及 `dual_side` 右半幅 `/Rect` 横向平移 `+CropBox.width`）尚未重映射。 | `src/fidelpdf/passes/pass9_writer.py` 新增 `_remap_annots`（1~2 天） |
| **G2** | PRD §8 / SPEC §1.2 | **超大文件（`> 500 页`）分片流式执行与内存回收** | `pass0_gatekeeper.py` 与 `IRDocument` 已写入 `chunked_execution = true` 标记，但 `pipeline.py` 仍按整本遍历累加页对象，尚未按 PRD §8 落实“每 20 页/批 + 跨批 `flow_link` 前瞻缓冲 + `gc.collect()` 限制峰值 `<= 1.5GB`”。 | `src/fidelpdf/pipeline.py` 改造分批 parse/render 调度（2~3 天） |
| **G3** | PRD §7.3 | **前端微调台补全高阶交互** | 当前 [index.html](../src/fidelpdf/server/static/index.html) 已支持 PNG 预览、双击编辑、单块拖拽、调字号、锁定、重译、导出；尚未完成：左侧 `PDF.js` 原生矢量渲染、8 控制点独立拉伸缩放、“重置恢复自适应字号”按钮、顶部 `WARN_OVERFLOW`/`FALLBACK` 预警汇总直达列表、以及单页 `WARN_PAGE_TRANSLATE_FAILED` 失败重跑按钮。 | `src/fidelpdf/server/static/index.html` + 新增单页重译接口（3~5 天） |
| **G4** | PRD §9.2 | **20~30 份高难度 Golden 样本基准门禁与耗时 CI 断言** | 已交付 `fidelpdf qa` 命令；尚未建立固定脱敏测试语料库（含纯CPU解析速度 `<= 0.35s/页`、体积比 `<= 1.5x` 自动化压测断言）。 | `tests/` + 语料脚本（1~2 天） |

### P1 — 体验精修与小语种边界补齐

| 编号 | PRD 来源 | 待做功能点 | 代码现状与缺口 | 改造落点 |
| :---: | :--- | :--- | :--- | :--- |
| **G5** | SPEC §2.3 | **行内混排富文本 `BlockIR.spans` 渲染与多色切换** | Schema 已定义 `spans` 列表，目前仅作字段留存，Pass 7/9 按统一区块样式排印；若单句内包含“加粗关键词+蓝色超链接+红色警告词”，译后将统一为段首主色。 | `pass6`（XML/HTML 标签保留语义段）+ `pass7/9` 分片塑形（3~4 天） |
| **G6** | PRD §6.4 / §7.3 | **全书术语表 UI 编辑与局部重排连动** | API 与 CLI 支持传入 `--glossary`；Web 工作台尚无侧边术语表编辑器及全书一致性重刷按钮。 | `server/app.py` + `index.html`（1~2 天） |
| **G7** | PRD §6.5 / SPEC §2.3 | **竖排日/韩/繁中版面处理 (`writing_mode="vertical"`)** | Schema 与 Pass 3 已识别竖排旋转信息；Pass 7 尚未支持竖排直出转横排安全重构或保留竖排流。 | `pass3` + `pass7_typesetter.py` + `pass9_writer.py`（3 天） |
| **G8** | PRD §6.5 | **单页级矢量旋转区块 (`BlockIR.rotation != 0`) 回写验证** | Schema 含 `rotation` 且 `pass7` 锁垂直窄边栏，但大角度斜置水印/斜排标签译后按斜角旋转写回尚未覆盖完整测试。 | `pass9_writer.py` + 单测（1 天） |

---

## 三、Phase 2（视觉图文深水区）待做项目清单

虽然当前已提前交付 `PP-DocLayoutV3` 与 `RapidOCR + OpenCV` 实色/TELEA 修图，距离 MRD & PRD 中 Phase 2 的**高复杂画册/红章/拍照件全能级交付**，以下能力仍待接入：

1. **`LaMa`（Apache-2.0）深度学习背景修复接入**
   - 现状：多色/摄影背景目前回退 OpenCV `cv2.INPAINT_TELEA`，面对复杂纹理、渐变海报或商品摄影图存在模糊涂抹感。
   - 目标：将 `LaMa` ONNX（或 Serverless GPU 推理服务）作为 `inpaint_page_image` 的高级插件分支，仅在 `bg_frac < 0.30` 复杂底纹上触发（避免全页跑模型耗时）。
2. **红章 / 手写批注顶层前景蒙版（`PageIR.foreground_overlays`）**
   - 现状：`PageIR.foreground_overlays` 已预留且能自动锁住孤立手写签名；但若扫描公章红印压在文字上，尚未实现 OpenCV HSV 红色印章自动抠图并与译文叠印后再“红章顶层回盖”（印章压住译文，防擦字缺印角）。
3. **手机拍照透视矫正与阴影均衡**
   - 现状：应对扫描仪/平拍证件效果稳定，尚未接入手机歪斜拍照梯形矫正与光照不均去阴影预处理。
4. **漫画 / 设定集气泡识别与拟声词嵌字**
   - 需求来源：[REQUIREMENTS_AND_STRATEGY.md](./REQUIREMENTS_AND_STRATEGY.md) §2 场景 2，需定制气泡分割与手写体/美术字渲染策略。

---

## 四、Phase 3（SaaS 商业化上线）待做项目清单

1. **云端异步任务集群**：接入 Redis 任务队列与独立 Worker，替换当前单机内存 `asyncio` SSE；为重度 `LaMa` 页接 Serverless GPU。
2. **前 3 页免费预览钩子 & 混合计费**：上传后前 3 页高清渲染开放微调，第 4 页起遮罩解锁；点数包 + 订阅制 + Stripe / 微信支付宝收银台。
3. **企业安全与隐私**：用户鉴权、多租户工作区隔离、企业私有术语库管理、24 小时源文件自动定时粉碎销毁。
