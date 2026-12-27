# FidelPDF

商用协议零风险（零 AGPL）、纯 CPU 可运行、保留原版面与底图的交付级 PDF 翻译引擎与本地双栏微调工作台。

## 快速开始

```bash
# 1. 创建虚拟环境并安装（含 RapidOCR 与 PP-DocLayoutV3 视觉通道）
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # Linux/macOS: source .venv/bin/activate
pip install -e ".[dev,vision]"

# 2. 配置 .env 环境变量（详见 docs/DEPLOYMENT.md），随后运行测试或启动工作台
pytest -q
fidelpdf serve --host 127.0.0.1 --port 8000 --workspace-root ./workspace
```

## 文档导航

- **[系统架构与工程设计规范（v1.3 唯一事实标准）](./docs/DESIGN_SPEC.md)**
  - **Single Source of Truth**：四通道全链路架构（`native_vector` / `ocr_inpainted` / `bypass_clean` / `bypass_visual`）、Pass 0~9 算法与护栏设计、IR Schema v1.2+ 现行契约、CLI/HTTP+SSE 接口与全量环境变量。
- **[改动与优化修复清单](./docs/CHANGELOG_OPTIMIZATIONS.md)** · **[问题修复时间线清单 (15 项)](./docs/ISSUE_FIX_TIMELINE.md)**
  - 基于基线 `b590872` 以来全部模块修复与排版增强（假粗体/内联下划线清理、扫描件填空横线桥接与签名保护、字符预算分批与多语种数字校验、多脚本行距与照片避障等）。
- **[美术品化正文（矢量轮廓文字）重影：根因与通用解法](./docs/GHOST_ROOT_CAUSE_OUTLINED_TEXT.md)**
  - Figma/Canva 类导出件「文本层不绘制像素」导致的汉字叠英文；Pass 5 按块擦轮廓墨水 + `ink_erase_effect` 像素级重影验收。
- **[PRD 差距审计与待办演进清单](./docs/PRD_GAP_AND_ROADMAP.md)**
  - 逐条对照原 PRD 梳理超前交付项、Phase 1 剩余待做项（G1~G8）、Phase 2 视觉深水区与 Phase 3 SaaS 商业化路线图。
- **[测试流程与验收用例指南](./docs/TESTING_GUIDE.md)**
  - 自动化单测矩阵（343 个执行用例）、`fidelpdf qa` 质量门禁命令以及 7 大真实场景手工验收 Case。
- **[全局字号一致性求解（Type Scale Solver）](./docs/TYPE_SCALE_SOLVER.md)**
  - 排版一致性设计：Measure → Solve（分位 + PAVA）→ Commit → Verify；表格数字列 passthrough、离群提升与 `preserve|unify` 策略；`FIDELPDF_LAYOUT_ENGINE=global` 灰度开关。
- **[部署与运维指南](./docs/DEPLOYMENT.md)**
  - 字体依赖、ONNX 模型预热、`.env` 配置模板、`systemd` / Docker 部署与 Nginx SSE 反向代理配置。
- **上游规划参考**：
  - [需求分析与商业战略规划 (MRD & Strategy v2.1)](./docs/REQUIREMENTS_AND_STRATEGY.md)
  - [Phase 1 核心引擎 PRD (v1.2)](./docs/ENGINE_PRD_v1.md) · [PreFlightRouter 与持久层规格 (v1.2)](./docs/SPEC_PREFLIGHT_AND_IR.md) · [历史归档](./docs/archive/PRD_v1.2_legacy.md)
