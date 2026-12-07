# FidelPDF

商用协议零风险（零 AGPL）、保留原版面与底图、支持“无字干净底板 + 网页活画布微调”的交付级 PDF 翻译引擎与工作台。

## 文档导航

- **[需求分析与商业战略规划 (MRD & Strategy v2.1)](./docs/REQUIREMENTS_AND_STRATEGY.md)**
  - 7 大真实应用场景与优先级矩阵、竞品破局点、SaaS 变现与单位经济模型、零 AGPL 开源协议合规选型地图及三期路线图。
- **[Phase 1 核心引擎与微调工作台 PRD (施工级规格 v1.2)](./docs/ENGINE_PRD_v1.md)**
  - 9 步分诊汇合流水线（`source_ref.pdf + clean_base.pdf + base_ir.json` 派生多语种 `ir_{lang}.json`）、`pypdfium2 + pikepdf` 坐标-指令映射（`TJ` 数值偏移防幽灵字符 + 共享 XObject 写时拷贝）、块级/行内公式分流、`/ToUnicode CMap` 可检索回写、CLI/HTTP/SSE 接口与验收矩阵。
- **[PreFlightRouter 与中间持久层下钻契约 (架构规格 v1.2)](./docs/SPEC_PREFLIGHT_AND_IR.md)**
  - 文档级准入守卫、0~7 级短路页面分诊瀑布流（隐形层/扫描/转曲/空白/三档乱码/图文混排）、单页增量完美保真恢复原文与多语种写时拷贝底板隔离、IR JSON Schema v1.2 完整定义。
- **[历史文档归档 (已废弃备份)](./docs/archive/PRD_v1.2_legacy.md)**
  - 早期单文件草案归档备份（仅供演进历史追溯，不作为现行研发依据）。
