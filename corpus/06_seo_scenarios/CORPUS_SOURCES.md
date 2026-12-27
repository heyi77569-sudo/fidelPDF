# 06_seo_scenarios 语料来源清单（2026-12-26 拉取）

全部为**公开可访问的官方样张 / 政府表格 / 银行披露文件**，非真实个人证件。下载后已逐个做渲染验收（首页非白像素占比 ≥ 0.018），无空白页。

| 场景目录 | 文件 | 语言 | 页数 | 类型 | 来源 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `bank_statement/` | `合成_英语_支票账户测试对账单_2026-09.pdf` | 英 | 2 | 测试用合成账单（文首自证 "made-up data … not issued by any bank"，ReportLab 生成） | https://getutilly.com/sample/citizens.pdf |
| `bank_statement/` | `真实_英语_Truist银行_企业运营账户对账单_2025-01.pdf` | 英 | 2 | **真实**企业账户对账单（Coweta County Development Authority 运营户，Truist 承做，公开披露） | https://choosecoweta.com/wp-content/uploads/2025/02/Operational-Acct.pdf |
| `birth_certificate/` | `es_acta_nacimiento_formato.pdf` | 西（墨） | 6 | 墨西哥《出生证明统一格式》官方规范（含全要素字段） | http://www.diputados.gob.mx/documentos/N_Acta_Nacimiento.pdf |
| `birth_certificate/` | `de_geburtsurkunde_muster.pdf` | 德（奥） | 2 | 奥地利《出生证明》法定样张（BGBl. II Nr. 1/2010） | https://www.ris.bka.gv.at/Dokumente/BgblAuth/BGBLA_2010_II_1/COO_2026_100_2_580464.pdfsig |
| `birth_certificate/` | `fr_acte_naissance_formulaire.pdf` | 法 | 2 | 法国司法部《出生证明》表格模板（Bulletin Officiel n°96） | https://www.justice.gouv.fr/sites/default/files/migrations/portail/bulletin-officiel/2-dacs96d.pdf （取第 9/10 页） |
| `marriage_certificate/` | `es_acta_matrimonio.pdf` | 西 | 4 | 西班牙《婚姻登记证》法定模板（BOE 1956） | https://www.boe.es/datos/pdfs/BOE//1956/049/A01122-01125.pdf |
| `marriage_certificate/` | `de_eheurkunde_muster.pdf` | 德 | 2 | 德国 Eheurkunde 官方样张（EU IMI 公共文件库） | https://ec.europa.eu/internal_market/imi-net/repositories/commonly-used-public-documents/_docs/images/60178-1.pdf |
| `marriage_certificate/` | `intl_acte_mariage_5langues.pdf` | 法/德/意/荷/土 | 3 | CIEC 国际婚姻证书五语对照模板 | https://ciec1.org/wp-content/uploads/2025/03/Conv_03_modele2.pdf |
| `diploma_transcript/` | `de_diplomurkunde_muster.pdf` | 德 | 1 | 巴伐利亚州《Diplomurkunde》法定样张 | https://www.gesetze-bayern.de/Content/Pdf/BayBFHDiplomV-ANL_1?all=False |
| `drivers_license/` | `en_dl_id_specimen_aamva.pdf` | 英 | 4 | AAMVA 2025 驾照/身份证卡面设计标准（含竖版样张） | https://www.aamva.org/getmedia/81af105d-8b1b-45e1-aa46-f1800a259ed1/AAMVADLIDCardDesignStandard2025.pdf |
| `apostille/` | `hcch_apostille_model.pdf` | 多语 | 7 | 海牙 Apostille 公约官方样本说明（含 9cm 方章样式） | https://assets.hcch.net/docs/0db1d63a-1b52-45a2-aaa0-fbb7b324ec7a.pdf |
| `legal_contract/` | `en_service_agreement_template.pdf` | 英 | 11 | EU IP Helpdesk 服务合同模板 | https://intellectual-property-helpdesk.ec.europa.eu/document/download/cc2ae1cb-3003-4956-80f9-8fc5745ff050_en |
| `medical_record/` | `en_cms1500_claim_form.pdf` | 英 | 4 | 美国 CMS-1500 医疗申报表官方版 | https://www.cms.gov/Medicare/CMS-Forms/CMS-Forms/downloads/cms1500.pdf |

> 2026-12-27 目录整理：原 `es_boa_estado_cuenta.pdf`（BofA 西语「Cómo leer su estado de cuenta」）与 `de_kontoauszug_muster.pdf`（BHW 德语 Kontoauszug 图例）已移出本目录，文件不在库内；`real/` 子目录取消，真实件并入根目录。

## 已有（上一轮）

| 目录 | 文件 | 说明 |
| :--- | :--- | :--- |
| `bank_statement/` | `样张_英语_堪萨斯城商业银行_支票账户结单_2003-06.pdf` | 银行发放的 demo 结单（户名 "Jane Customer" 占位），非真实个人 |
| `bank_statement/` | `合成_德语_德国邮政银行_对账单标注样张_扫描版.pdf` / `合成_西语_对账单演示件_扫描版.pdf` / `合成_西语_对账单演示件_文本版.pdf` | 既有样张（德语件页首 "MUSTER"，Max Mustermann；西语件自证 "EXTRACTO BANCARIO FICTICIO"） |
| `bank_statement/` | `真实_英语_大通银行_商业支票账户对账单_2014-2015.pdf` | **真实** Chase 对账单 10 页（Bering Straits Securities Inc.，OCR 文本层），SEC 诉讼附件 |
| `bank_statement/` | `真实_英语_破产法院卷宗_对账单附件_2026-10_账号打码.pdf` | **真实** 破产卷宗附件（Storj Labs 案 26-62642，Doc 216-1），账号打码 `######2757` |

## 待补（本轮未拿到）

| 场景 | 缺口 | 原因 |
| :--- | :--- | :--- |
| 全部场景 | **中文样证**（出生医学证明 / 结婚证内页 / 学士学位证书，带红章与底纹） | 中文样证多为图片，需图搜后转 PDF；且政府站点对脚本抓取有 WAF |
| `diploma_transcript/` | 英文 / 西语学位证样张 | Purdue 学位证样张页有 TSPD 反爬（返回 HTML），需浏览器另存；西语 `título universitario` 未命中可直接下载的官方 PDF |
| `medical_record/` | 中文病历 / 化验单；西语 historia clínica | Johns Hopkins、UW Medicine、PMC 三处均返回 403/HTML，未拿到 |
| `legal_contract/` | 中文合同、德语 Vertrag | 未搜 |

## 使用提示

1. 除标 `真实_` 前缀的三份外，其余都是**官方空白样张 / 合成演示件**，字段名与版式真实，但没有真实个人数据 —— 可直接用于公开产品图。
2. `真实_英语_Truist银行_…`、`真实_英语_大通银行_…`、`真实_英语_破产法院卷宗_…` 含真实机构/账户/余额信息，作公开素材前先核对。
3. 压测重点：西语 `…演示件_文本版` 的 `1.234,56` + 金额右对齐、德语 `…标注样张_扫描版` 的 `EUR XXX,xX` 掩码位与双栏、大通扫描件的劣化 OCR 文本层、法院附件的 `日/月/年` 日期格式。
