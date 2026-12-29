# FidelPDF 总体规划与文档总纲（Master Plan · SSOT）

> **版本**：V1.0 ｜ **更新日期**：2026-12-29 ｜ **合规红线**：全栈商业友好协议（`Apache-2.0 / MIT / MPL-2.0 / BSD / OFL`），**零 `AGPL-3.0 / GPL-3.0`**。
> **定位**：面向海外及出海专业用户的**交付级 PDF 高保真翻译与活画布精修 SaaS**（未来可扩展零 AGPL 商用 API 与多格式）。

---

## 一、全仓唯一文档地图（一份事实只写在一处）

| 模块 | 文档路径 | 唯一职责（Single Source of Truth） |
| :--- | :--- | :--- |
| **总纲与规划** | [docs/00_MASTER_PLAN.md](./00_MASTER_PLAN.md) | 产品定位、全链路阶段规划、验证指标与文档总导航 |
| **产品设计** | [docs/01_PRODUCT_DESIGN.md](./01_PRODUCT_DESIGN.md) | 方案 B 定价与扣点、前 3 页水印防白嫖漏斗、活画布体验、退款与 `/admin` 后台 |
| **后端与数据库** | [docs/02_BACKEND_ARCHITECTURE.md](./02_BACKEND_ARCHITECTURE.md) | Next.js + FastAPI + Worker 进程隔离、PostgreSQL 全表 Schema、扣点幂等事务、并发控制与 24h 粉碎 |
| **测试与并发压测** | [docs/03_TESTING_AND_LOAD.md](./03_TESTING_AND_LOAD.md) | 引擎 L0/L1/L2 回归门禁（407 单测 + 28 Golden 样卷）、后端并发/账本测试、多用户压测方案与前端 E2E |
| **生产部署与运维** | [docs/04_DEPLOYMENT_OPS.md](./04_DEPLOYMENT_OPS.md) | 单机 Docker Compose 生产拓扑（Caddy/Next.js/API/Worker/PG）、环境变量、SSE 代理、备份与监控 |
| **缺陷台账与红线** | [docs/FIX_LOG.md](./FIX_LOG.md) | 引擎与视觉高频冲突红线、`FIX-001`～`FIX-081+` 修复溯源（改动核心引擎前必查） |
| **底层引擎专题** | `docs/engine/` | [架构设计](./engine/DESIGN_SPEC.md) · [分诊与 IR](./engine/SPEC_PREFLIGHT_AND_IR.md) · [全局字号求解](./engine/TYPE_SCALE_SOLVER.md) · [回写算法](./engine/WRITEBACK_LOGIC.md) · [轮廓字重影](./engine/GHOST_ROOT_CAUSE_OUTLINED_TEXT.md) · [优化记录](./engine/CHANGELOG_OPTIMIZATIONS.md) |
| **SEO 与增长** | `marketing/` | [SEO_SSOT.md](../marketing/SEO_SSOT.md) · [选词打法 SOP](../marketing/SEO_KEYWORD_PLAYBOOK.md) · [竞品与定价拆解](../marketing/COMPETITOR_RESEARCH.md) |
| **历史归档** | `docs/archive/` | 15 份早期阶段草稿/旧报告（只读留档，不再作为开发依据） |

---

## 二、截至 2026-12-29 资产盘点（已完成 vs 商业化缺口）

| 维度 | 已就绪资产 | 商业化核心缺口（V1.0 必补） |
| :--- | :--- | :--- |
| **核心引擎 (`src/`)** | Pass 0～9 四通道全通、零 AGPL 纯 CPU 运行、红章/签名顶层无损、轮廓字擦除、图内字修图、407 单测 + 28 份 Golden 样卷门禁 | 需为商业化增加「免费前 3 页预览水印渲染」与「页级计费清单（矢量 1 点 / 扫描与图内字 2 点）」接口 |
| **Web 与 SEO (`web/`)** | Next.js 15 App Router 全静态 53 页（10 母题 × 4 语 = 40 SEO 页 + 首页/工作台）、免登录 1 击上传、SSE 快启、活画布微调 | 补齐真实登录态、定价与充值弹窗、导出扣点拦截、`/admin` 轻量运维台与 GA4/PostHog 埋点 |
| **后端服务与数据** | 单进程 FastAPI 原型（本地目录 `workspace/` + 进程内 `PDFIUM_LOCK` 线程锁） | **缺 PostgreSQL 持久化**、账号鉴权、原子点数账本、MoR 支付 Webhook、**独立 Worker 进程隔离**与并发压测 |

---

## 三、总体商业演进规划（拒绝盲目堆功能，用真单验证）

| 阶段 | 时间周期 | 核心目标与交付物 | 验收门槛 / 决策闸门 |
| :--- | :---: | :--- | :--- |
| **Stage 1：V1.0 极简商业闭环** | 1～2 周 | 1. 落地 PostgreSQL 全表 Schema 与独立 Worker 队列；<br>2. 上线账号 + 方案 B 点数账本（**\$4.99/15点、\$14.99/80点、\$49/350点**）+ 水印预览防白嫖 + MoR 支付；<br>3. 跑通后端并发/扣点压测 + Docker Compose 生产部署，正式域名上线现网 40 个 SEO 页。 | 1. 并发压测达标（零 OOM、零超卖、SSE 首包 `< 0.5s`）；<br>2. 真实付款 → 充点 → 翻译 → 导出无水印 PDF 全链路通过；<br>3. GSC 收录 `sitemap.xml`。 |
| **Stage 2：14 天生死验证期** | 上线后 2 周 | 1. **暂停新增 SEO 页**，让现网 40 页挂机走沙盒；<br>2. 拍 3 条 30 秒高反差对比视频投 Reddit / YouTube / X / 小红书，拉 500～1,000 精准试用；<br>3. 直联 20 家外贸/翻译社/开发者测 B 端大包与零 AGPL API 意愿；<br>4. 提交 Product Hunt + 25 个导航站拿首批外链破 DR 0。 | **硬止损线**：500～1,000 精准试用后若不足 5～10 付费单且无 B 端/API 询单 → 立刻复盘止损或转型；跑出真实付费则按高价值人群重仓 Stage 3。 |
| **Stage 3：高客单与规模化增长** | 第 2～3 月 | 1. 针对复购人群补 **Pro 月付（\$24/月）** 与 **不限席位 Team（\$69/月）**；<br>2. 若 B 端 API 询单旺盛，开放按页计费商业 API Key；<br>3. 围绕实测转化最高的垂直场景按 pSEO 流水线扩池至 35～45 母题。 | 混合 ARPU 抬升至 **\$20～\$35+**，向 **\$3,000+/月** 推进（MRR + 点数包 + API 三路并进）。 |
| **Stage 4：V1.5 多格式放大** | 跑通正向 ROI 后 | 经 Ahrefs 5 步验真后优先接入结构化 XML 格式（`PPTX / DOCX / XLSX / EPUB`），复用同一账号、术语库与点数账本把词池放大 2～3 倍。 | 新格式单页成本低于 PDF、边际毛利 ≥ 85%。 |

---

## 四、核心技术选型锁定（V1.0 生产基线）

1. **全局唯一部署开关（单机优先）**：配置层仅暴露唯一的 `FIDELPDF_DEPLOY_MODE=standalone | cluster`（默认 `standalone` 单机 Docker Compose 合跑 `control` + `worker` + 共享单份 ONNX `vision-svc`，本地 NVMe 零外部存储依赖）；多机扩容时仅改这一开关为 `cluster` 自动切 Cloudflare R2/S3 + 外部 `vision-svc`，业务代码**零重写**。
2. **数据库与队列合一**：采用 **PostgreSQL 16** 同时承载业务表、原子点数账本与任务队列（`FOR UPDATE SKIP LOCKED`），V1.0 **零 Redis 运维负担**，且天然具备强一致事务与横向扩容平滑迁移路径。
3. **支付通道**：海外优先接入 MoR 平台（**Creem / LemonSqueezy / Paddle**，自动处理全球 VAT 税务，支持 Card / Apple Pay），后期国内引流按需补支付宝/微信。
