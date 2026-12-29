# FidelPDF

商用协议零风险（零 `AGPL-3.0 / GPL-3.0`）、纯 CPU 可运行、保留原版面与底图的交付级 PDF 翻译引擎、活画布微调工作台与海外商业化 SaaS（Next.js 15 + FastAPI + PostgreSQL 16 + Docker Compose）。

## 快速开始

```bash
# 1. 创建虚拟环境并安装核心引擎（含 RapidOCR 与 PP-DocLayoutV3 视觉通道）
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev,vision]"

# 2. 运行引擎测试与 Golden 门禁（配置 .env 详见 docs/04_DEPLOYMENT_OPS.md）
./scripts/gate.sh l1              # 407 个引擎单测
./scripts/gate.sh l2-only         # 28 份 Golden 真实样卷门禁

# 3. 本地启动引擎服务与 Next.js 前端
fidelpdf serve --host 127.0.0.1 --port 8000 --workspace-root ./workspace
cd web && npm install && npm run dev
```

## 全仓文档总导航（Single Source of Truth）

- **[00 · 总体规划与文档总纲](./docs/00_MASTER_PLAN.md)** — 项目定位、资产盘点、V1.0→V1.5 里程碑、14 天生死验证闸门与全仓文档地图。
- **[01 · 产品设计规格书](./docs/01_PRODUCT_DESIGN.md)** — 免登录前 3 页水印防白嫖漏斗、方案 B 永不过期点数包（\$4.99 / \$14.99 / \$49）、按页扣点明细、活画布、退款与 `/admin` 后台。
- **[02 · 后端架构、数据库与并发设计](./docs/02_BACKEND_ARCHITECTURE.md)** — Docker Compose 生产拓扑、API 与快慢双车道 Worker 进程隔离、PostgreSQL 16 全表 DDL、扣点防超卖行锁与 Webhook 幂等事务。
- **[03 · 自动化测试与并发压测体系](./docs/03_TESTING_AND_LOAD.md)** — L1～L5 测试金字塔（407 单测 + 28 Golden 样卷 + PG 账本并发测试 + Locust 四场景压测 SLA + Playwright E2E + CI）。
- **[04 · 生产部署与运维指南](./docs/04_DEPLOYMENT_OPS.md)** — 单机 Docker Compose 6 容器编排、Caddy SSE 零缓冲代理、环境变量、冷备与 4 条告警红线。
- **[核心引擎缺陷台账与红线](./docs/FIX_LOG.md)** — `FIX-001`～`FIX-081+` 溯源与高频冲突红线（修改核心引擎前必查）。
- **底层引擎专题（`docs/engine/`）**：
  - [四通道架构规范](./docs/engine/DESIGN_SPEC.md) · [分诊与 IR](./docs/engine/SPEC_PREFLIGHT_AND_IR.md) · [全局字号求解](./docs/engine/TYPE_SCALE_SOLVER.md) · [回写算法](./docs/engine/WRITEBACK_LOGIC.md) · [轮廓字重影解法](./docs/engine/GHOST_ROOT_CAUSE_OUTLINED_TEXT.md) · [优化记录](./docs/engine/CHANGELOG_OPTIMIZATIONS.md)
- **SEO 与增长体系（`marketing/`）**：
  - [SEO 唯一事实标准 (SEO_SSOT.md)](./marketing/SEO_SSOT.md) · [长尾词挖掘与冲榜 SOP](./marketing/SEO_KEYWORD_PLAYBOOK.md) · [竞品与定价拆解](./marketing/COMPETITOR_RESEARCH.md)
- **历史归档**：[docs/archive/](./docs/archive/)（15 份早期草稿与旧报告，仅留档参考）
