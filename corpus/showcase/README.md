# FidelPDF Showcase PDF Asset Library

按门户与场景（1:1 对齐 `web/src/content/seo/` 的 10 大母题）整理的展示样卷资产库。

## 设计原则
1. **零破坏黄金门禁**：现有 `corpus/01_*` ~ `06_*` 与 `corpus/ostrelle-bag-en.pdf` 继续供 `corpus/golden_manifest.json`（28 份 L2 回归门禁）及单测稳定引用，**严禁移动或重命名**。
2. **一场景一目录**：`01_translate-brochure/` ～ `10_translate-research-paper/` 存放各场景展示原件 PDF，与 [manifest.json](./manifest.json) 一一对应。
3. **单一事实清单 + 一键可复现出图**：所有展示原件、页码、目标语种与前端 `web/public/seo/` 输出路径统一登记在 `manifest.json`，由 `scripts/build_showcase_assets.py` 负责审计与重新渲染。

## 常用命令
```bash
# 1. 校验资产完整性（检查缺原件、缺 WebP、主封面撞图）
.venv/bin/python scripts/build_showcase_assets.py --check

# 2. 单独重跑并渲染某个场景（例：DJI 产品说明书 P14 & P65 -> EN/DE/JA）
.venv/bin/python scripts/build_showcase_assets.py --render --scenario translate-technical-manual

# 3. 单独重跑某个样卷与指定目标语种
.venv/bin/python scripts/build_showcase_assets.py --render --scenario translate-scanned-document --sample scanned_sbi --langs en
```
