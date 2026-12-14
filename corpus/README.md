# 真实语料回归库（Corpus）与 A/B 评测使用指南

> 本目录用于存放本地真实测试 PDF（已在 `.gitignore` 中忽略，**不会提交到 Git**）。

## 一、目录分类

请按版面特征将遇到过问题的 PDF 放入对应子目录（建议每份只抽 **1～3 个代表页**，跑得快且易定位）：

| 目录 | 适用文档类型 |
| :--- | :--- |
| `01_tables_reports/` | 复杂表格、合并单元格、检验报告、财务报表 |
| `02_academic_twocol/` | 双栏学术论文、数学公式、上标/脚注 |
| `03_brochure_manual/` | 外贸画册、产品说明书、多栏图文混排 |
| `04_scanned_seal/` | 扫描件、手机拍照件、红章 / 骑缝章 / 手写签名 |
| `05_multilang_misc/` | 多语种（日/韩/德/阿/竖排）、可填表单、其他疑难页 |

## 二、可选配置 `corpus/manifest.json`

如需为特定 PDF 指定页码、目标语言、预设或术语表，可在 `corpus/manifest.json` 中配置（按相对路径或文件名匹配）：

```json
{
  "01_tables_reports/inspection.pdf": {
    "pages": "1-2",
    "lang": "en",
    "preset": "contract_finance",
    "glossary": { "检验结论": "Inspection Conclusion" }
  }
}
```

## 三、常用 A/B 评测命令

### 1. 离线快速排版 A/B（`mock` 翻译，零 API 费用，测 Pass 3/7/9）

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --provider mock --max-pages 3
```

### 2. 真实翻译 A/B（`openai`，共享 `corpus/_cache/tx_cache.json` 不重复计费）

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --provider openai --lang zh --max-pages 3
```

### 3. 导出异常页 Debug Bundle（IR JSON + bbox/table 叠加图）

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --provider mock --debug-bundle
```

### 4. 作为回归门禁（发现指标退化返回非零退出码）

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --provider mock --fail-on-regression
```

默认对比：**Arm A** (`FIDELPDF_LAYOUT_ENGINE=legacy`) vs **Arm B** (`FIDELPDF_LAYOUT_ENGINE=global`, `FIDELPDF_FONT_SCALE_SYNC=doc`)，也可通过 `--arm-a-env KEY=VAL` / `--arm-b-env KEY=VAL` 对比任意环境变量组合。报告生成在 `corpus/_reports/<timestamp>/report.html`。
