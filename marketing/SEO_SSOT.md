# FidelPDF SEO 唯一事实标准（Single Source of Truth · V5.1 实测锁盘版）

> **生效日期**：2026-12-28 ｜ **数据底座**：100% 实测溯源——[marketing/data/Keyword Stats*.csv](file:///d:/personal-project/fidelPDF/marketing/data/)（130 个非零 GKP 词）+ [marketing/data/ahrefs_verified.csv](file:///d:/personal-project/fidelPDF/marketing/data/ahrefs_verified.csv)（**13 个决胜词完整 SERP URL 级验真**）。
> **权威声明**：本文为全仓库唯一有效的 SEO 规划、词库、页数口径与施工顺序。历史旧稿（100 页 / 60 页）与退役的 `marketing/seo/` 静态目录已彻底从工作区清除（Git 历史可查）。

---

## 一、数据纪律与 5 步判词铁律（永久禁止水分）

1. **只认垂直专页 `Traffic`，严禁采信通用大页总流量**：实测已铁证 `ilovepdf.com/es/traducir-pdf`（34K/490 词）、`canva.com/features/pdf-translator/`（5.3K/254 词）均为全站汇总流量，归因给单个长尾词会虚高 **100～750 倍**（如 `es.smartcat.com/translate-large-pdf/` 精准 #2 仅 **45/月**）。
2. **任何新增候选词入库前必须过 5 步验真**：① 顶部有无 `AI Overview`；② 前 4 名 URL 是专页还是通用页；③ 最低 `DR` 与 `Domains`（识破法语 `KD 6` 巨头清场的假低 KD）；④ 专页 `Traffic` 与 `Keywords` 梯度；⑤ 商业意图是否匹配 PDF 工具付费（剔除 `menu translation` 游客拍照 App 意图）。

---

## 二、唯一页数口径与实测战略定调

| 阶段 | 范围定义 | 母题数 | 语种数 | 场景落地页 | 当前状态 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Phase 1（现网基线）** | 8 个垂直文档母题 × 现网 4 语（`en/zh/ja/de`） | 8 | 4 | **32 页**（含首页/工作台共 40 本地化页） | ✅ 已上线（Next.js `45/45` SSG） |
| **Phase 2A（立刻开工 · 最高 ROI）** | 精修现网 6 个实测真金矿页 + 新增 **`/translate-large-pdf`** 与 **`/translate-scanned-document`**（主力打 `/de/`）× 4 语 | 10 | 4 | **40 页** | 🔜 **第一优先施工** |
| **Phase 2B（英文高客单垂直扩池）** | 复制 `RushTranslate/Bluente/Scholaro` 已验证的 KD 0 垂直专页模式，经 5 步验真后补 8～12 个英文高客单垂直母题（`transcript`/`contract`/`user-manual`/`annual-report`/`ebook` 等） | 18～22 | 4 | **72～88 页** | 📅 逐词 Ahrefs 验真后批量扩 |
| **Phase 2C（增量小语种）** | 按需开 `/ko/`（韩语 0 链稳健）与 `/es/`（长尾补充）；**取消**为通用词抢开 `/fr/` | 按需 | 5～6 | 视 ROI 扩展 | 📅 放英文高客单盘之后 |
| **Phase 3（冻结区）** | 英文通用语种对（KD 21–36 巨头垄断）与竞品横评 | 冻结 | — | 不计入当前盘子 | ❄️ 全站 `DR ≥ 25` 后评估 |

---

## 三、13 个 Ahrefs 实测词全盘天梯（100% 剔除通用页水分）

### A. 已上线 8 个垂直母题（源码：`web/src/content/seo/index.ts`）

| 评级 | 现网 Slug | 核心实测词 | GKP 月搜档 (YoY) | CPC (USD) | Ahrefs KD | AI 摘要 | **真实专页月流**（URL 级验真） | 实测门槛与优化要点 |
| :-: | :--- | :--- | :---: | :---: | :-: | :-: | :---: | :--- |
| **🔥 S0** | `/translate-legal-document` | `translate legal documents` | **5,000** (`0%`) | **\$1.15–\$11.84** | **6** | **无** | **767～989 / 月** | #1 仅 **7 链**，#5 Smallpdf AI 进前 5；**H1/Title 打准复数 + 对比 \$24.95/页** |
| **🔥 S0** | `/translate-diploma` | `diploma translation` | **500** (`0%`) | **\$1.67–\$7.67** | **0** | **无** | **84～459 / 月** | #1 仅 **3 链**，DR 34 排 #3，AI 页排 #4；同步覆 `transcript`（+900%） |
| **✅ S1** | `/translate-technical-manual` | `technical manual translation` | **500** (`+900%`) | **\$0.31–\$36.32** | **1** | 有 | **37～102**（宽词 **381**） | #2 仅 **1 链**，**首页 0 家 AI 工具**；超高 B2B 客单（Hero #2） |
| **✅ S1** | `/translate-medical-record` | `medical record translation` | **50** / 5,000 | **\$2.63–\$18.57** | **0** | **无** | **39～224 / 月** | **DR 24 (0 链) 排 #4、DR 33 (2 链) 排 #2**；SI 单位保护 + 24h 粉碎 |
| **✅ S1** | `/translate-brochure` | `brochure translation` | **500** (`0%`) | \$0.64–\$7.91 | **0** | 有 | **46～103 / 月** | 前 5 全 **0～1 链**，**首页 0 家 AI 工具**；合 `catalog` 词簇 + Hero #1 门面 |
| **✅ S1** | `/translate-bank-statement-pdf` | `bank statement translation` | **500** (`0%`) | **\$2.35–\$8.85** | **0** | 有 | **16～92 / 月** | 前 5 全 **0～1 链**，AI 工具排 #3/#6；**前 9 URL 均无 `-pdf`，后期配 `/translate-bank-statement` 301** |
| **B1** | `/translate-sds` | `sds translation` | **500** (`+900%`) | **\$2.38–\$45.02** | 0* | — | 低流超高客单 | B2B 合规超高价长尾，页脚图译出 + 红章无损 |
| **B2** | `/translate-research-paper` | `research paper translation` | **500** (`0%`) | \$0.11–\$2.35 | 待核 | — | 学术订阅盘 | 吃双栏论文/公式复购订阅 |

### B. 痛点与多语种候选词（5 步实测分级：留 2、缓 3、砍 2）

| 决策 | 关键词（国家） | GKP 档 (YoY) | CPC (USD) | KD | AI 摘要 | **真实专页月流** | 实测真相（源自 `ahrefs_verified.csv`） |
| :-: | :--- | :---: | :---: | :-: | :-: | :---: | :--- |
| **🔥 必建 #1** | `translate large pdf` (US) | **500** (`0%`) | \$0.54–\$3.02 | **5** | 有 | **18**(#4) ~ **1,000**(#3 DR 0) | **DR 0 / UR 0 / 2 链** 直接踩掉 DR 73 排 #3；覆盖 30+ 词簇冲前 3（**新建 `/translate-large-pdf`**） |
| **✅ 顺手建 #2** | `gescannte pdf übersetzen` (DE) | **500** (`0%`) | \$0.68–\$2.81 | **1** | 有 | **75～131 / 月** | 前 4 **0 在线工具**（0–2 链博客/视频）；现网已有 `/de/`，低成本建 `/de/translate-scanned-document` |
| **⏸️ 推后** | `대용량 pdf 번역` (KR) | **500** (`0%`) | \$0.39–\$1.13 | **0** | 有 | **30～36**（评测 190） | 0–1 链稳进前 4，但纯工具单页偏薄，放 Phase 2C 开 `/ko/` 时做 |
| **⏸️ 推后** | `traducir pdf grande` (ES) | **500** (`0%`) | \$0.15–\$1.06 | **6** | 有 | **仅 45 / 月**（#2 专页） | 34K/2.3K 铁证为 iLovePDF/Smallpdf 通用页汇总，单页仅 45/月且低价 |
| **⏸️ 仅引流** | `translate scanned document` (US) | **5,000** (`0%`) | \$0.20–\$2.92 | **24** | 无 | **~130 / 月**（#2 Reddit） | Canva(44链)+iLovePDF(60链) 夹击，DR 0 不硬刚；改为去 #2 Reddit 帖自然引流 |
| **❌ 砍掉** | `menu translation` (US) | **5,000** (`0%`) | \$0.38–\$1.80 | **6** | 无 | **13**（B2B）~ **88**（569链） | 游客手机拍照 App 意图错位 + B2B 排版仅 13/月 |
| **❌ 砍掉** | `traduire pdf anglais français` (FR) | **5,000** (`0%`) | \$0.11–\$0.90 | **6** | 有 | **无专页存活** | **假低 KD 陷阱**：AI Overview + iLovePDF + Google 翻译 + Canva 全清场 |

---

## 四、剔除水分后的真实商业账本（三档诚实测算，绝不拿 #1 天花板当保守值）

> **算账底线**：Ahrefs 实测已证明流量存在明显“#1 悬崖”（如 `diploma` #1=459、#3=84、#4=35；`medical` #1=224、#2=39；`bank` #2=92、#3=16）。因此对已验真 7 个英文页（`legal`、`large-pdf`、`diploma`、`manual`、`medical`、`brochure`、`bank-statement`）必须按 **三档排名** 分别算账：

| 档位（仅看已验真 7 个英文核心页） | 各页对应 Ahrefs 实测参照 | 7 页合计自然月流 | 按 3% 转化 × \$25 客单 | 诚实结论 |
| :--- | :--- | :---: | :---: | :--- |
| **真正保守（全员排 #3～#4）** | `legal`(200) + `large`(50) + `diploma`(35) + `manual`(40) + `medical`(39) + `brochure`(46) + `bank`(16) | **~426 / 月** | ~\$320 / 月 | 仅靠 7 页排 #3～#4 远远不够 \$3K |
| **合理中性（全员稳坐 #2～#3）** | `legal`(500) + `large`(300) + `diploma`(84) + `manual`(102) + `medical`(80) + `brochure`(80) + `bank`(50) | **~1,200 / 月** | ~\$900 / 月 | 健康的初期验证盘（约占 \$3K 目标的 1/3） |
| **理论上限（7 页全部登顶 #1）** | `legal`(989) + `large`(1,000) + `diploma`(459) + `manual`(381) + `medical`(224) + `brochure`(103) + `bank`(92) | **~3,248 / 月** | ~\$2,400 / 月 | **极端天花板，绝不能当作保守预期** |

> **给业务排期的真实结论**：在“稳坐 #2～#3（单页均值 50～150/月）”的现实假设下，冲 **\$3,000/月** 约需 **4,000 精准高客单月流**——光靠 7 页远远不够，必须靠 **「30～45 个逐词 5 步验真的高客单专页矩阵（英文垂直 + 德/日/韩复用）」+「Reddit/导航站/复购订阅」** 叠出来！

---

## 五、永久红线与排雷清单（严禁回流）

1. **英文通用语种对（KD 21～36，DR < 25 禁碰）**：`translate spanish/german/french/chinese/arabic pdf to english` 被 Canva / Adobe / iLovePDF / Smallpdf 通用页通吃。
2. **政府身份证件与强公证章覆写（合规风控红线）**：`drivers license`、`birth/marriage/divorce certificate`、`passport`、`apostille` —— 触碰伪造证件风控且移民局强制人工公证签章，**全站禁做**。
3. **药监人工合规招标词（伪高 CPC）**：`medical device`（\$56.57）、`ifu`（\$33.09）、`pharmaceutical`、`clinical trial`。
4. **已实测淘汰词**：`menu translation`（游客拍照 App 意图）、`traduire pdf anglais français`（法语假低 KD 巨头清场）、`traducir pdf sin perder formato`（YoY `-90%`）、`translate pdf keep formatting`（GKP 仅 50，改为副词融入不单建页）、泛词 `translate pdf`（YoY `-90%` / \$0.02）。
5. **URL 命名铁律**：垂直文档主词 URL 与 H1 **不乱加 `-pdf` 后缀**（如 `bank statement` 前 9 名全为 `bank-statement`；功能痛点词 `translate-large-pdf` 除外）。

---

## 六、技术架构与防 Thin Content 铁律

- **唯一渲染架构**：`Next.js App Router`（[web/src/app/[locale]/[slug]/page.tsx](file:///d:/personal-project/fidelPDF/web/src/app/%5Blocale%5D/%5Bslug%5D/page.tsx)）全量 **SSG / ISR 静态直出**；数据经 [web/src/lib/contentStore.ts](file:///d:/personal-project/fidelPDF/web/src/lib/contentStore.ts) 读取，未来运维后台（`/admin`）仅调 [api/ops/revalidate](file:///d:/personal-project/fidelPDF/web/src/app/api/ops/revalidate/route.ts) 触发按需重生成（零伤害 SEO）。旧 `marketing/seo/` 静态目录已退役。
- **单页防薄页 5 件套**：① 首屏 1 次点击直传 + 免登录前 3 页快启预览；② 零裁切整页真对比图（逐张验收零重影/零漏译/红章二维码无损）；③ 痛点对照表（`VsComparisonSection`，英文垂直页明确对比人工 **\$24.95/页** 耗时 24h vs FidelPDF 秒级保版式 + 活画布微调）；④ 3 步流程 + 24h 粉碎信任条；⑤ 6+ 专属 FAQ（覆盖 20–50 个长尾词变体）+ `FAQPage` JSON-LD + `hreflang`。

---

## 七、最终确认的执行优先级（1 → 2 → 3 → 4）

1. **🥇 第 1 步（立刻见效，半天）**：
   - 新建 **`/translate-large-pdf`**（× 4 语，覆盖 `large / over 10mb / long / pdf book` 30+ 词簇，直打 DR 0 吃千流机会）；
   - 新建 **`/translate-scanned-document`**（× 4 语，主力吃德语 `gescannte pdf übersetzen` KD 1 零在线工具蓝海）；
   - 精修已上线 **`/translate-legal-document`**（H1/Title 打准复数 `Translate Legal Documents` + 对比 \$24.95/页人工机构）与 **`/translate-diploma`**（补齐 `transcript` +900% 变体）。
2. **🥈 第 2 步（抢跑 Google 沙盒）**：带着 **40 页**（10 母题 × 4 语）上线正式域名、提 Google Search Console + `sitemap.xml`，并配置 `/translate-bank-statement` 的规范 URL / 301 重定向。
3. **🥉 第 3 步（变现闭环）**：在 Google 沙盒爬坡期内完成 **账号登录 + 免费 3 页额度 / Stripe 支付退款 + 运维后台（`/admin`）**，同步去 `translate large pdf`（#2）与 `translate scanned document`（#2）的 Reddit 帖自然引流 + Product Hunt / AI 导航站拿首批 5～10 条高质量外链（跨过 3～7 链门槛！）。
4. **4. 扩池放量（Phase 2B）**：继续按 5 步法验真扩充 **8～12 个英文 KD 0 高客单垂直文档页**（并补测日语 5 个高频短词 GKP），把月流稳步推过 3,500～8,000（\$3,000+/月）。
