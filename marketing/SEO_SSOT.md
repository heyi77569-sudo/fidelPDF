# FidelPDF SEO 唯一事实标准（Single Source of Truth · V5.0 严格溯源版）

> **生效日期**：2026-12-28 ｜ **数据纪律**：**零拍脑袋、零混用竞品通用页总流量、每一行数据必须可溯源到 `marketing/data/` 原始导出文件或实测截图。**
> **权威声明**：本文为全仓库唯一有效的 SEO 规划、词库与建页标准。历史草稿（旧 100 页 / 旧 60 页）已归档至 [marketing/archive/](file:///d:/personal-project/fidelPDF/marketing/archive/)。

---

## 一、数据可信度铁律（为什么推出 V5.0）

复核原始 CSV 后，我们发现旧版 V3/V4 文档存在 **2 处严重数据污染**，V5.0 起永久禁止：
1. **严禁把 Ahrefs「竞品通用大页整页 Traffic」当成单个长尾词流量**：如 `iLovePDF` 通用页的 `34K` / `3,400` 是其靠几百个大词汇总出来的总流量，不能归因给 `traducir pdf sin perder formato`（原始 GKP 仅 `500` 且 **YoY `-90%`**）或 `große pdf übersetzen`（原始 GKP 仅 `50`）。
2. **强制区分三类独立指标**（严禁混写进同一列）：
   - **GKP 月搜档 & YoY & CPC**：100% 来自 `marketing/data/Keyword Stats*.csv`（注意：GKP 免费档为 10 倍区间，`50`=10–100，`500`=100–1K，`5,000`=1K–10K；汇率统一按 `1 USD = 32 TWD` 换算）。
   - **Ahrefs 词级 KD & SERP 对手形态**：必须记录前 5 名是 **「专页」** 还是 **「大厂通用 `/translate-pdf` 页」**、最低 `DR / Domains`。
   - **专页可参考月流**：**仅当**前排存在垂直专页（非通用大页）时才记录其 `Traffic`，否则标为 `通用页不可折算`；尚未留存原始截图/导出的 Ahrefs 项一律标 `⏳ 待复核`。

---

## 二、唯一页数口径（现网代码 vs 分期目标）

| 阶段 | 范围定义 | 母题数 | 语种数 | 场景落地页 | 当前状态 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Phase 1（现网基线）** | 8 个垂直文档母题 × 现网 4 语（`en/zh/ja/de`） | 8 | 4 | **32 页**（含首页/工作台共 40 本地化页） | ✅ 已上线（Next.js `45/45` SSG） |
| **Phase 2A（数据复核后扩痛点）** | 按 Ahrefs 复核结果，从候选痛点池按 ROI 挑 Top 3～4 上线 × 4 语 | 11～12 | 4 | **44～48 页** | ⏳ **待 8 词 Ahrefs 精准复核后锁序** |
| **Phase 2B（蓝海语种放量）** | 按复核结果决定 `fr / ko / es` 先后顺序，扩至 7 语 | 11～12 (+特例) | 7 | **77～85 页** | 📅 依 Phase 2A 复核数据拍板 |
| **Phase 3（冻结区）** | 英文通用语种对（`spanish/german/chinese to english`）与竞品横评 | 冻结 | — | 不计入当前盘子 | ❄️ 须全站 `DR ≥ 25` 后评估 |

---

## 三、原始 GKP 实测总表（100% 源自 `marketing/data/`，零编造）

### A. 现网已上线 8 个垂直母题（源码：`web/src/content/seo/index.ts`）

| 商业位 | 现网 Slug | 核心检索词（GKP 原始原词） | GKP 月搜档 | YoY | CPC (USD) | CSV 来源 | Ahrefs KD / SERP 状态 |
| :-: | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Hero #1** | `/translate-brochure` | `brochure translation` / `catalog translation` | **500** / **500** | `0%` | \$0.64–\$7.91 | `22_09_26` | 旧录 KD 0（专页参考 103）`⏳ 待留档` |
| **Hero #2** | `/translate-technical-manual` | `technical manual translation` / `user manual` | **500** / **500** | **`+900%`** / `0%` | **\$0.31–\$36.32** | `22_07_20` | 旧录 KD 1（专页 102–381）`⏳ 待留档` |
| **Hero #3** | `/translate-bank-statement-pdf` | `translate bank statement` | **500** | `0%` | **\$2.35–\$8.85** | `22_09_26` | 旧录 KD 0（专页参考 92）`⏳ 待留档` |
| **Hero #4** | `/translate-diploma` | `diploma translation` / `transcript translation` | **500** / **500** | `0%` / **`+900%`** | **\$0.44–\$7.67** | `22_09_26` | 旧录 KD 0（专页参考 456）`⏳ 待留档` |
| **已上线** | `/translate-legal-document` | `translate legal documents` / `legal translation` | **5,000** / **5,000** | `0%` | **\$1.15–\$11.84** | `22_09_26` | **🔥 GKP 5,000 真大词** `⏳ 复核 #4` |
| **已上线** | `/translate-medical-record` | `translate medical records` / `medical translation` | **50** / **5,000** | `0%` | **\$2.63–\$18.57** | `22_09_26` | 旧录 KD 0（专页参考 224）`⏳ 待留档` |
| **已上线** | `/translate-sds` | `sds translation` / `msds` / `safety data sheet` | **500** × 3 | **`+900%`** | **\$2.38–\$45.02** | `22_09_26` | 旧录 KD 0（低流超高客单）`⏳ 待留档` |
| **已上线** | `/translate-research-paper` | `research paper translation` / `academic translation` | **500** / **5,000** | `0%` | \$0.11–\$2.35 | `22_07_20` | 学术订阅复购盘 `⏳ 待复核` |

### B. 候选新母题池（按原始 GKP 硬数据重排，严禁凭空臆测）

| 候选 Slug | 核心检索词（GKP 原始原词） | GKP 月搜档 | YoY | CPC (USD) | CSV 来源 | 复核结论 / 下一步 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `/translate-scanned-document` | `translate scanned document`（英）<br>`how to translate scanned pdf`（英） | **5,000**<br>**500** | **`0%`**<br>`0%` | \$0.20–\$2.92<br>\$0.15–\$1.90 | `23_28_12` | **🔥 重点复核 #2**（注：`translate scanned pdf` YoY `-90%`，主攻 `scanned document`） |
| `/translate-menu` | `menu translation`（英） | **5,000** | **`0%`** | \$0.38–\$1.80 | `22_13_13` | **🔥 重点复核 #3**（原始 GKP 达 5,000 且 `0%` 稳，必须确认前 5 对手强度） |
| `/translate-large-pdf` | `translate large pdf`（英）<br>`translate pdf book`（英） | **500**<br>**500** | **`0%`**<br>`-90%` | \$0.54–\$3.02<br>\$0.34–\$2.37 | `23_28_12` | **🔥 重点复核 #1**（高客单大文件刚需，复核 DR 0 专页实时排名与流量） |
| ~~`/translate-pdf-keep-layout`~~ | `translate pdf keep formatting` / `preserve layout` | **50** / **50** | `0%` | \$0.25–\$3.88 | `23_28_12` | ⬇️ **降级（不单独建 Top 3）**：英文/德文/日文保排版长句 GKP 均仅 50，改为副词融入首页与其他痛点页 |

---

## 四、非英语 5 国原始 GKP 实测表（剔除通用页流量幻觉）

> **注意**：下表 GKP 数字 100% 来自 [Keyword Stats 2026-12-27 at 23_28_12.csv](file:///d:/personal-project/fidelPDF/marketing/data/Keyword%20Stats%202026-12-27%20at%2023_28_12.csv)。此前旧文档里写的西语 `34K`、德语 `3,400` 均为前排竞品通用大页汇总流量，**已彻底清除，严禁作为单页流量预期**。

| 语种 | 状态 | 原始 GKP 关键词 | GKP 月搜档 | YoY | CPC (USD) | Ahrefs 复核状态 | 真实评估 |
| :---: | :---: | :--- | :---: | :---: | :---: | :--- | :--- |
| **法语 `/fr/`** | 📅 待扩 | `traduire pdf anglais français`<br>`traduire un pdf scanné` | **5,000**<br>50 | **`0%`**<br>`0%` | \$0.11–\$0.90<br>\$0.48–\$1.44 | **🔥 重点复核 #5**（France） | **非英语唯一实测 5,000 档大词**，需确认前 5 是否专页可打 |
| **德语 `/de/`** | ✅ 已上线 | `gescannte pdf übersetzen`<br>`große pdf übersetzen`<br>`pdf übersetzen layout beibehalten` | **500**<br>50<br>50 | **`0%`**<br>`0%`<br>`0%` | \$0.68–\$2.81<br>\$1.38–\$4.17<br>\$0.46–\$1.97 | **🔥 重点复核 #6**（Germany） | 德语主力词是 **`gescannte`（500 档）**，不是 `große`（仅 50 档） |
| **韩语 `/ko/`** | 📅 待扩 | `대용량 pdf 번역`<br>`pdf 번역 사이트`<br>`스캔 pdf 번역` | **500**<br>**500**<br>50 | **`0%`**<br>`0%`<br>`0%` | \$0.39–\$1.13<br>\$0.27–\$0.80<br>\$0.43–\$1.11 | **🔥 重点复核 #7**（South Korea） | 双 500 档稳健词，需核实 KD 0 与前排小站真实流量 |
| **西语 `/es/`** | 📅 待扩 | `traducir pdf grande`<br>`traducir pdf escaneado`<br>`traducir pdf de ingles a espanol`<br>~~`traducir pdf sin perder formato`~~ | **500**<br>**500**<br>**500**<br>500 | **`0%`**<br>**`0%`**<br>`0%`<br>**`-90%`** | \$0.15–\$1.06<br>\$0.14–\$0.90<br>\$0.12–\$0.78<br>\$0.16–\$0.82 | **🔥 重点复核 #8**（Spain/MX） | 主力词应是 `grande` / `escaneado`；**`sin perder formato` 跌 `-90%` 降级** |
| **日语 `/ja/`** | ✅ 已上线 | `pdf 翻訳 レイアウト そのまま`<br>`スキャン pdf 翻訳` | 50<br>50 | `0%`<br>`0%` | \$0.99–\$3.86<br>\$0.47–\$2.50 | **⏳ 缺高频短词 GKP** | 上次词太长导致仅 50 档，须先补测 5 个日语短词再定盘 |

---

## 五、红线与已证伪清单（严禁回流）

1. **英文通用语种对（DR < 25 严禁碰）**：`translate spanish/german/french/chinese/arabic pdf to english`（虽 GKP 5,000，但被 Canva/Adobe/iLovePDF/Smallpdf 通用页垄断，待全站 `DR ≥ 25` 后再评估）。
2. **政府身份证件与强公证章覆写（合规风控红线）**：`drivers license`、`birth/marriage/divorce certificate`、`passport`、`apostille` —— 触碰伪造证件风控且移民局强制人工公证签章，**全站文案与 SEO 页一律禁做**。
3. **药监强制人工招标词（伪高 CPC）**：`medical device`（\$56.57）、`ifu`（\$33.09）、`pharmaceutical`（\$15.91）、`clinical trial`（\$12.27）—— 实为人工合规外包招标。
4. **语义错位 / 官网霸屏 / 下行泛词**：`financial statement translation`（外币折算，PwC 霸屏）、`patent translation`（EPO/WIPO 霸屏）、泛词 `translate pdf`（GKP 500K 但 YoY **`-90%`**，CPC \$0.02–\$0.97）。
5. **命名铁律**：垂直文档主词 H1 与新 Slug **不乱加 `pdf` 后缀**（实测加后缀搜量骤降；功能痛点词如 `translate large pdf` 为自然搜法除外）。

---

## 六、技术架构、运维后台与防 Thin Content 铁律

- **唯一渲染架构**：`Next.js App Router`（[web/src/app/[locale]/[slug]/page.tsx](file:///d:/personal-project/fidelPDF/web/src/app/%5Blocale%5D/%5Bslug%5D/page.tsx)）全量 **SSG / ISR 静态直出**；内容读取统一走 [web/src/lib/contentStore.ts](file:///d:/personal-project/fidelPDF/web/src/lib/contentStore.ts)，未来运维后台（`/admin`）更新内容后仅调用 [api/ops/revalidate](file:///d:/personal-project/fidelPDF/web/src/app/api/ops/revalidate/route.ts) 触发 ISR 重建，**严禁改回纯客户端渲染**。旧 `marketing/seo/` 静态目录已退役。
- **单页防 Thin Content 5 件套**：① 首屏 1 次点击直传 + 免登录前 3 页快启预览；② 零裁切整页真对比图（逐张肉眼验收零重影/零漏译/红章二维码无损）；③ 痛点对照表（`VsComparisonSection`）；④ 3 步工作流与 24h 粉碎信任条；⑤ 6+ 专属 FAQ 与 `FAQPage` JSON-LD + 规范 `hreflang` 互指。
- **路由兼容**：英文无前缀（`/`），其余语种带前缀（`/zh/`、`/ja/`、`/de/`）；上线生产域名时为 `/translate-bank-statement` 配置对 `/translate-bank-statement-pdf` 的 `301` 跳转。

---

## 七、精准锁盘所需最小复核数据（完成后永久写入 `marketing/data/ahrefs_verified.csv`）

> 在拿到下列 2 组精准一手数据前，**不对 6–9 个月收入做虚高估算**；拿到后 10 分钟内即可锁定全站唯一、100% 精准的建页与扩语种顺序：
>
> 1. **Ahrefs 免费 KD 检查器（https://ahrefs.com/keyword-difficulty）8 个决胜词截图/前 5 行**：
>    - 英文（`United States`）：`translate large pdf`、`translate scanned document`、`menu translation`、`translate legal documents`
>    - 非英语（切对应国）：`traduire pdf anglais français`（France）、`gescannte pdf übersetzen`（Germany）、`대용량 pdf 번역`（South Korea）、`traducir pdf grande`（Spain / Mexico）
>    - **记录要求**：`KD` + 前 5 名的 **完整 URL（区分专页 vs 通用页）** + `DR` + `Domains` + `Traffic` + `Keywords`。
> 2. **GKP 补测 12 个短头词（所有地区 + 所有语言，导出 1 份 CSV 放进 `marketing/data/`）**：
>    - 日语：`pdf 翻訳 そのまま`、`pdf 翻訳 日本語`、`英語 pdf 翻訳`、`論文 pdf 翻訳`、`pdf 翻訳 無料`
>    - 德语：`pdf übersetzen deutsch`、`pdf dokument übersetzen`、`englische pdf übersetzen`
>    - 法语：`traduire un pdf`、`traduire pdf en français`
>    - 西语：`traducir pdf`、`traducir pdf de inglés a español`
