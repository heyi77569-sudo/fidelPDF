# FidelPDF SEO 与 pSEO 唯一事实标准（Single Source of Truth · V6.0）

> **生效日期**：2026-12-29 ｜ **数据底座**：100% 实测溯源——[Keyword Stats*.csv](file:///d:/personal-project/fidelPDF/marketing/data/)（130 个非零 GKP 词）+ [ahrefs_verified.csv](file:///d:/personal-project/fidelPDF/marketing/data/ahrefs_verified.csv)（**13 个决胜词完整 SERP URL 级验真**）。
> **权威声明**：本文为全仓库唯一有效的 SEO 调研、词库账本与 pSEO 打法标准（隶属于 [00_MASTER_PLAN.md](../docs/00_MASTER_PLAN.md) 总纲；历史旧稿与退役 `marketing/seo/` 已彻底清除）。

---

## 零、已完成工作回顾（截至 2026-12-29 · PDF SEO 基线）

| 维度 | 已落盘成果（100% 与代码一致） |
| :--- | :--- |
| **1. 架构与路由** | 搭建完成 Next.js App Router（`web/`）全静态 **SSG/ISR** 架构，支持 4 语种（`en` 无前缀、`/zh`、`/ja`、`/de`），自动生成 `sitemap.xml`、`robots.txt`、Canonical、`hreflang`（含 `x-default`）、`SoftwareApplication` 与 `FAQPage` JSON-LD；预留服务端仓库 [contentStore.ts](file:///d:/personal-project/fidelPDF/web/src/lib/contentStore.ts) 与运维后台按需刷新接口 [api/ops/revalidate](file:///d:/personal-project/fidelPDF/web/src/app/api/ops/revalidate/route.ts)（不伤 SEO）。 |
| **2. 现网已建 SEO 页** | 已上线 **10 个母题 × 4 语 = 40 个场景落地页**（加 4 首页 + 4 工作台共 **53/53** 静态构建全绿）：`translate-brochure`、`translate-technical-manual`、`translate-bank-statement`（旧 `-pdf` 已配 `301`）、`translate-diploma`、`translate-legal-document`、`translate-large-pdf`、`translate-scanned-document`、`translate-medical-record`、`translate-sds`、`translate-research-paper`。 |
| **3. 高转化交互与样张** | 完成 Plan A 主打宣传语、**1 次点击直传 + 全屏拖放**、免登录前 3 页快启预览（SSE 零缓冲首事件 `0.11s`）、**零裁切整页对比 Hero**（竖版左右对照 / 横版卷帘 + 200% 全屏检视）、可见「支持文件清单」词簇墙、痛点对比表与 6+ 场景 FAQ；全部 38 张在用 WebP 样张逐张验收（含 `FIX-081` SGS 页脚底图全译+红章无损、Nanlite 画册、建行流水、德比学位证、CWDZ 规格表）。 |
| **4. 数据验真与代码大清仓** | 完成 130 词 GKP 核查与 13 词 Ahrefs URL 级验真，拆穿西语 `34K` 通用页幻觉、法语假低 KD 与 `menu` 手机 App 错位；彻底清空 195 个退役静态 HTML/废稿/废图（减重 ~33 MB），实现 **`UNUSED: 0` / `MISSING: 0`**。 |

---

## 一、数据纪律与 5 步判词铁律（永久禁止水分）

1. **只认垂直专页 `Traffic`，严禁采信通用大页总流量**：实测已铁证 `ilovepdf.com/es/traducir-pdf`（34K/490 词）、`canva.com/features/pdf-translator/`（5.3K/254 词）均为全站汇总流量，归因给单个长尾词会虚高 **100～750 倍**（如 `es.smartcat.com/translate-large-pdf/` 精准 #2 仅 **45/月**）。
2. **任何新增候选词入库前必须过 5 步验真**：① 顶部有无 `AI Overview`；② 前 4 名 URL 是专页还是通用页；③ 最低 `DR` 与 `Domains`（识破法语 `KD 6` 巨头清场的假低 KD）；④ 专页 `Traffic` 与 `Keywords` 梯度；⑤ 商业意图是否匹配 PDF 工具付费（剔除 `menu translation` 游客拍照 App 意图）。

---

## 二、唯一页数口径与实测战略定调

| 阶段 | 范围定义 | 母题数 | 语种数 | 场景落地页 | 当前状态 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Phase 1（现网基线）** | 8 个垂直文档母题 × 现网 4 语（`en/zh/ja/de`） | 8 | 4 | **32 页**（含首页/工作台共 40 本地化页） | ✅ 已上线（Next.js `45/45` SSG） |
| **Phase 2A（已完成 · 最高 ROI）** | 精修现网王牌页（`/translate-legal-document`、`/translate-diploma`）+ 新增 **`/translate-large-pdf`** 与 **`/translate-scanned-document`** × 4 语 | 10 | 4 | **40 页**（含首页/工作台共 48 本地化页） | ✅ **已上线（Next.js 53/53 SSG）** |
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
| **✅ S1** | `/translate-bank-statement` | `bank statement translation` | **500** (`0%`) | **\$2.35–\$8.85** | **0** | 有 | **16～92 / 月** | 前 5 全 **0～1 链**，AI 工具排 #3/#6；**已规范去 `-pdf` 后缀，旧 `/translate-bank-statement-pdf` 已配全语种 `301`** |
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

## 四、剔除水分后的真实商业账本（按方案 B 阶梯点数包 + 1.5%～2.5% 真实转化率）

> **定价与转化现实**：已拍板 **方案 B（纯永不过期点数包）**——**\$4.99（15 点） / \$14.99（80 点，推荐） / \$49（350 点）**，矢量页 1 点/页、扫描或图内字 2 点/页，预估混合客单 **\$12～\$15**。同时对标 Google 工具类自然 SEO 行业基准，全链路「**访客 → 付费**」真实转化率应按 **1.5%（保守 1.0% / 极佳 2.5%）** 核算，不再使用偏乐观的 4%～5%。Ahrefs 实测同时证明存在“#1 悬崖”（如 `diploma` #1=459 → #3=84；`medical` #1=224 → #2=39；`bank` #2=92 → #3=16）。

| 档位（已验真 7 英文核心页 / 现网 40 页） | 预估自然月流 | 按 1.5% 转化 × \$14 混合客单 | 按 2.5% 转化 × \$14 混合客单 | 诚实结论 |
| :--- | :---: | :---: | :---: | :--- |
| **7 页保守（全排 #3～#4）** | **~426 / 月** | ~\$90 / 月 | ~\$149 / 月 | 仅够冷启动验通闭环 |
| **7 页中性（稳坐 #2～#3）** | **~1,200 / 月** | **~\$252 / 月** | **~\$420 / 月** | 健康初期验证盘 |
| **7 页理论上限（全拿 #1）** | **~3,248 / 月** | ~\$682 / 月 | ~\$1,137 / 月 | 极端天花板，绝不当保守预期 |
| **现网全盘（10 母题 × 4 语 = 40 页中性）** | **1,500～2,200 / 月** | **~\$315～\$462 / 月** | **~\$525～\$770 / 月** | SEO 挂机复利副引擎，单靠它不够 \$3K |

### 反推 \$3,000/月 与止损策略（拒绝死磕纯 SEO）
- **纯散客流量门槛**：按混合客单 \$15（200 单/月）与 1.5%～2.5% 访客付费率反推，需要 **8,000～13,300 精准月流**——纯靠 DR 0 新站 SEO 单独扛起极慢且风险高。
- **正确定位 SEO**：现网 **40 页立刻随 V1.0 上线挂机走 Google 沙盒**，在 14 天快测验证跑出真实付费人群前，**暂不盲目扩建第 41～100 页**。
- **三路合击破 \$3,000/月**：① 14 天视觉对比短视频（Reddit/YouTube/X/小红书）快测真实付费；② 顺着高价值人群切入 **Pro/Team 订阅（\$24/\$69 月付）与零 AGPL 商用 API**（拉高 ARPU/LTV，把流量门槛腰斩）；③ 跑出赚钱场景后再按 pSEO 流水线定向扩池 + V1.5 扩 Office/EPUB 格式。

---

## 五、永久红线与排雷清单（严禁回流）

1. **英文通用语种对（KD 21～36，DR < 25 禁碰）**：`translate spanish/german/french/chinese/arabic pdf to english` 被 Canva / Adobe / iLovePDF / Smallpdf 通用页通吃。
2. **政府身份证件与强公证章覆写（合规风控红线）**：`drivers license`、`birth/marriage/divorce certificate`、`passport`、`apostille` —— 触碰伪造证件风控且移民局强制人工公证签章，**全站禁做**。
3. **药监人工合规招标词（伪高 CPC）**：`medical device`（\$56.57）、`ifu`（\$33.09）、`pharmaceutical`、`clinical trial`。
4. **已实测淘汰词**：`menu translation`（游客拍照 App 意图）、`traduire pdf anglais français`（法语假低 KD 巨头清场）、`traducir pdf sin perder formato`（YoY `-90%`）、`translate pdf keep formatting`（GKP 仅 50，改为副词融入不单建页）、泛词 `translate pdf`（YoY `-90%` / \$0.02）。
5. **URL 命名铁律**：垂直文档主词 URL 与 H1 **不乱加 `-pdf` 后缀**（如 `bank statement` 前 9 名全为 `bank-statement`；功能痛点词 `translate-large-pdf` 除外）。

---

## 六、网站 pSEO（程序化 SEO）系统打法（可无限复制的 4 步流水线）

FidelPDF 不写手工重复 HTML，也不搞只换标题的空壳垃圾页，而是跑通了 **「数据验真 → 结构化模板 → 真差异化防薄页 → 按需静态发布」** 四步 pSEO 流水线：

1. **选词准入闸门（只做验真蓝海）**：每个新母题上线前必过「GKP 初筛 → Ahrefs 5 步 URL 级验真」（详见 [SEO_KEYWORD_PLAYBOOK.md](./SEO_KEYWORD_PLAYBOOK.md) 第七节）并记入 `ahrefs_verified.csv`——**无专页存活、意图错位、或被巨头通用页清场的词一律不立项**。
2. **1 套引擎 + 数据驱动建页（`M 母题 × L 语种`）**：
   - 新增 1 个母题只需在 `web/src/content/seo/`（未来接入运维后台 DB + [contentStore.ts](file:///d:/personal-project/fidelPDF/web/src/lib/contentStore.ts)）配置 1 份结构化元数据，`Next.js` 通过 `generateStaticParams` 自动编译为 **全量静态 HTML** + 自动注入 `sitemap.xml`、`hreflang`、`Canonical`、`SoftwareApplication` 与 `FAQPage` JSON-LD；未来运维后台修改文案或样张后调用 `/api/ops/revalidate` 秒级 ISR 刷新，**零伤害 SEO**。
3. **单页防 Thin Content 与吃 50 词簇 6 件套（每页强制配齐）**：
   - ① **1 次点击预设直传 + 免登录前 3 页快启**（每页自动带入专属 `preset` / `translateImagesDefault` / `sourceSlug`）；
   - ② **零裁切整页真对比样张 + 200% 全屏检视**（上线前逐张肉眼验收，绝无重影/漏译/红章破损）；
   - ③ **`Title/H1` + `H2/H3` 精准打主词与核心变体**（绝不靠无效的 `<meta name="keywords">`）；
   - ④ **可见「支持文件清单（`supportedDocs`）」模块**，自然铺开 8～12 个高价值长尾文件类型；
   - ⑤ **痛点参数对比表（`VsComparisonSection`）+ 3 步流程 + 24h 粉碎信任条**（直击人工 \$24.95/页与大厂 5MB/10MB 限制）；
   - ⑥ **专属长尾 FAQ + 通用 CRO FAQ 双融合** + 底部「其他场景」网格互链传导站内权重。
4. **两阶段品类节奏（彻底拉齐、不冲突）**：
   - **V1.0 上线期聚焦 PDF**：用现成 40 页 + 引擎抢跑 Google 沙盒与首单收款，绝不因扩格式拖慢上线；
   - **V1.5 增长期数据驱动扩格式**：先按 5 步法验真 `PPTX / DOCX / XLSX / EPUB`，按实测 ROI 优先接入 XML 结构化格式（工程难度远低于 PDF），复用同一套账号/术语库/\$9.9 点数包把词池放大 2～3 倍。

---

## 七、后续工作总路线图（严格按 P0 → P1 → P2 → P3 推进）

| 优先级 | 阶段目标 | 具体待办事项（可验收交付物） |
| :-: | :--- | :--- |
| **🔥 P0** | **V1.0 极简商业闭环上线**<br>（立刻做 · 1～2 周） | 1. **账号 + 方案 B 点数账本**：PostgreSQL 原子账本、免登录前 3 页带水印预览防白嫖、导出扣点（矢量 1 点 / 扫描与图内字 2 点）与失败自动回滚、MoR 支付接入（\$4.99/15点、\$14.99/80点、\$49/350点）；<br>2. **轻量运维后台（`/admin`）**：订单与退款、用户点数调账、漏斗转化统计、SEO 样张发布（联动 `/api/ops/revalidate`）；<br>3. **Docker Compose 生产部署与挂机沙盒**：正式域名上线现网 **40 个 SEO 页**，提交 GSC + `sitemap.xml`。 |
| **🚀 P1** | **14 天生死验证与破 DR 0**<br>（上线后 2～4 周） | 1. **14 天非 SEO 快测真付费**：去 Reddit 痛点帖（`translate large pdf` #2、`translate scanned document` #2 等）答疑；发 3 条 30 秒对比短视频（DeepL 崩版 vs FidelPDF 1:1 还原+活画布）到 YouTube / X / 小红书，并直联 20 家外贸/翻译社/开发者测 B 端与零 AGPL API 意愿；<br>2. **首批 15～25 条干净外链**：提交 Product Hunt、AlternativeTo、TAAFT / Toolify / SaaSHub 等，跨过 3～7 链首页门槛；<br>3. **漏斗埋点与硬止损复盘**：接入 GA4 / PostHog，追踪 `落地页 → 上传 → 3 页预览 → 付费` 实测转化率，按 14 天验证结果决定重仓方向。 |
| **📈 P2** | **pSEO 横向扩池**<br>（持续 · 每周 3～5 页） | 1. **按 5 步法验真并拆建英文高客单垂直专页**（向 35～45 个母题推进）：优先验真 `transcript translation`（+900%）、`contract translation`、`user manual translation`、`catalog translation`、`thesis/dissertation`、`annual report`、`tender/rfp`、`blueprint`、`deepl 5mb limit` 等；<br>2. **非英语精准补全**：补测 5 个日语高频短词 GKP（`pdf 翻訳 そのまま` 等）；按首波转化数据决定是否开放 `/ko/`（韩语 0 链稳健盘）。 |
| **⚡ P3** | **V1.5 多格式放大**<br>（首单跑通后启动） | 1. 先用 Ahrefs 5 步法验真 `powerpoint translation`、`excel translation`、`ebook translation`、`word document translation`（GKP 均达 5,000 档）；<br>2. 按实测 ROI 优先接入 XML 格式（`PPTX / DOCX / XLSX / EPUB`）直连现有翻译引擎、术语库与 \$9.9 点数包，并同步上线对应 pSEO 矩阵冲破 **\$3,000+/月**。 |
