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

### 3. 全页数跑（`--max-pages 0` = 整本），只导异常页图片

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --provider mock --max-pages 0 --images issue
```

### 4. 导出异常页 Debug Bundle（IR JSON + bbox/table 叠加图）

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --provider mock --debug-bundle
```

### 5. 单份深挖（保留 workspace，事后可进目录看 clean_base / tx_cache / IR）

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --only bitcoin --provider mock --max-pages 0 --images all --dump-ir all --debug-bundle --keep-workspace workspace/ab_debug
```

### 6. 作为回归门禁（退化或失败样本返回非零退出码）

```powershell
.venv\Scripts\python.exe scripts/ab_benchmark.py --corpus corpus --provider mock --fail-on-regression --fail-on-error
```

默认对比：**Arm A** (`FIDELPDF_LAYOUT_ENGINE=legacy`) vs **Arm B** (`FIDELPDF_LAYOUT_ENGINE=global`, `FIDELPDF_FONT_SCALE_SYNC=doc`)，也可通过 `--arm-a-env KEY=VAL` / `--arm-b-env KEY=VAL` 对比任意环境变量组合。报告生成在 `corpus/_reports/<timestamp>/report.html`。

## 四、报告产物与排查入口

```
corpus/_reports/<timestamp>/
├── report.html      # 汇总卡片 + 失败样本面板 + 类别聚合(01~05) + 文档级指标表 + 逐页三联图 + block 级 src→dst 折叠表
├── summary.json     # 全量结构化结果：results / errors / corpus_files(md5) / meta(git_rev, env_snapshot)
├── pdfs/*__armA|armB.pdf   # 两臂成品 PDF，永远保留，可直接拖进阅读器核对
├── images/          # 逐页 原稿/A/B 三联图（由 --images all|issue|none 控制，issue 只导异常页）
└── debug/           # 异常页 IR JSON + bbox 叠加图（--debug-bundle 时）
```

排查顺序建议：

1. **失败样本面板** → 哪份 PDF 在 `parse` / `arm_a` / `arm_b` / `export` 阶段炸了，带 traceback 尾部；单份失败不会中断整批。
2. **类别聚合表** → 哪一类版面（01 表格 / 02 双栏 / 03 画册 / 04 扫描 / 05 多语种）整体退化。
3. **文档级指标表** → 红底格子是变差项，`通道` 列看该文档走的 `native_vector` / `ocr_inpainted` / `bypass_*`。
4. **逐页卡片** → 点开 `block 级文本/尺寸明细`，直接对 `src_text` vs `dst_text`、`src_bbox`、字号、告警；未纳入 `--max-pages` 的页会以灰色「未纳入评测」标注，不会伪装成干净页。

> `corpus/*.pdf` 被 `.gitignore` 忽略；`rename_manifest.json` 记录了归档时的「原文件名 → 新路径 + 语种 + 是否扫描件 + md5」，需要回滚直接照它 mv 回去。

