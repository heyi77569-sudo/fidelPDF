# FidelPDF

商用协议零风险（零 AGPL）、保留原版面与底图、支持“无字干净底板 + 网页活画布微调”的交付级 PDF 翻译引擎与工作台。

## 文档导航

- **[需求分析与商业战略规划 (MRD & Strategy v2.1)](./docs/REQUIREMENTS_AND_STRATEGY.md)**
  - 7 大真实应用场景与优先级矩阵、竞品破局点、SaaS 变现与单位经济模型、零 AGPL 开源协议合规选型地图及三期路线图。
- **[Phase 1 核心引擎与微调工作台 PRD (施工级规格 v1.1)](./docs/ENGINE_PRD_v1.md)**
  - 9 步编译器式流水线（含独立 `clean_base.pdf` 无字底板与共享 XObject 写时拷贝）、统一左上角坐标系契约、`pypdfium2 + pikepdf` 坐标-指令映射、IR JSON Schema v1.1、块级/行内公式分流、`/ToUnicode CMap` 可检索回写、CLI/HTTP/SSE 接口与验收矩阵。
- **[历史文档归档](./docs/archive/PRD_v1.2_legacy.md)**
  - 原始 `PRD.md` (v1.2) 备份。
