# FidelPDF SEO 唯一事实标准（Single Source of Truth · V4.0）

> **生效日期**：2026-12-28 ｜ **适用范围**：产品、前端（`web/`）、内容运营与未来运维后台
> **权威声明**：本文为全仓库 **唯一有效的 SEO 规划、词库、页数口径与技术规范**。历史草稿 `SEO_MASTER_STRATEGY_3K.md`（95/100 页旧案）与 `SEO_KEYWORDS.md`（60 页旧案）均已归档至 [marketing/archive/](file:///d:/personal-project/fidelPDF/marketing/archive/)，不再作为依据。
> **关联参考**：选词实操方法论见 [SEO_KEYWORD_PLAYBOOK.md](./SEO_KEYWORD_PLAYBOOK.md)；竞品基准见 [COMPETITOR_RESEARCH.md](./COMPETITOR_RESEARCH.md)；207 词 GKP 原始数据见 `marketing/data/`。

---

## 一、历史口径冲突说明与唯一页数定稿

### 为什么旧文档里一会说 100 页、一会说 60 页？
1. **旧版 95～100 页（早期猜想，已作废）**：在跑 Ahrefs 之前，预估了 **24 个英文通用语种对页**（如 `translate spanish/german/chinese pdf to english`）+ 8 个竞品横评页，拼出 95～100 页。
2. **Ahrefs 实测证伪（砍掉血海）**：25+ 词分国 SERP 实测证明，英文通用语种对全在 **KD 21～36**，被 Canva（DR 93）/ Adobe（DR 95）/ iLovePDF（DR 83）/ Smallpdf（DR 84）用通用页垄断，DR 0 新站绝不硬刚。
3. **旧版 60 页（V3.0，已升级）**：砍掉血海后按「10 英文页 × 6 语」算出 60 页，但当时仍按旧 FastAPI 静态 HTML 估算，未对齐 Next.js 真实 4 语上线现状（含 `/zh/`）与最终商业优先级。

### 唯一事实页数口径（Next.js `M 个母题 × L 个语种` 矩阵）

| 阶段 | 范围定义 | 母题数 | 语种数 | 场景落地页数 | 对应 Google 海外页（不含 `/zh/`） | 当前状态 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Phase 1（现网基线）** | 8 个垂直文档母题 × 现网 4 语（`en/zh/ja/de`） | 8 | 4 | **32 页**（含首页/工作台共 40 本地化页） | 24 页 | **✅ 已上线跑通**（Next.js `45/45` SSG） |
| **Phase 2A（高流补缺）** | 补齐 **4 个 KD 0～9 痛点母题**（大文件/扫描件/菜单/保排版）× 现网 4 语 | 12 | 4 | **48 页** | 36 页 | 🔜 **下一优先级** |
| **Phase 2B（满配冲 \$3K）** | 扩展 3 个实测蓝海语种（`fr/es/ko`）至 7 语 + 1 个法语特例高潜页 | 12 (+1) | 7 | **85 页** | **73 页** | 📅 接入 `fr/es/ko` 后开放 |
| **Phase 3（中期冻结）** | 竞品替代横评（4～6 页）与英文语种对（须全站 `DR ≥ 25` 后评估） | 冻结 | — | 不计入当前盘子 | — | ❄️ **DR 0 阶段严禁开工** |

> **一句话记住口径**：现在已上线 **32 个场景页**（8×4）；补完 4 个必做痛点页是 **48 页**（12×4）；放开法/西/韩 3 个蓝海语种后满配 **85 个全站场景页（其中面向 Google 海外 6 国核心盘 = 73 页）**。

---

## 二、12 个核心母题 Slug 唯一清单（代码与 SEO 严格对齐）

> 商业展示顺序严格遵循产品拍板优先级：**海外宣传册 > 操作手册与图纸 > 银行流水 > 官方学历证书 > 法律/医疗/SDS/学术**；痛点流量引擎以 **`/translate-large-pdf`** 为第一爆点。

### A. 已上线 8 个垂直文档母题（Phase 1 · 源码见 `web/src/content/seo/index.ts`）

| 优先级 | 现网 Slug（不可随意改名） | 商业/SEO 定位 | Ahrefs KD | 单页月流参考 | CPC (USD) | SERP 实测门槛 | 现网状态 & 代表样张 |
| :-: | :--- | :--- | :-: | :-: | :-: | :--- | :--- |
| **Hero #1** | `/translate-brochure` | 外贸画册 / 品牌宣传册（主推） | **0** | **103** | \$0.6–\$7.9 | UR 4–14，0–1 外链 | ✅ 已上线（Nanlite Forza 150 + Google.org 2025） |
| **Hero #2** | `/translate-technical-manual` | 操作手册 / 工程 CAD 图纸（主推） | **1** | **102～381** | **\$0.3–\$36.3**（+900%） | UR 4–9，1–5 外链 | ✅ 已上线（SGS 全译含页脚图 + APC CAD + CWDZ 规格表） |
| **Hero #3** | `/translate-bank-statement-pdf` | 银行流水 / 财务对账单（主推） | **0** | **92** | \$2.4–\$8.9 | 前排 0–1 链（待配 `/translate-bank-statement` 301） | ✅ 已上线（建设银行流水 + Truist/Chase） |
| **Hero #4** | `/translate-diploma` | 官方学历学位 / 成绩单（主推） | **0** | **456** | \$0.4–\$9.2（+900%） | 0 广告/0 摘要，#1 仅 1–3 链 | ✅ 已上线（英国德比大学学位证 + 成绩单） |
| **S0** | `/translate-legal-document` | 法律合同与商业条款 | **0～11** | **107～897** | **\$0.5–\$12.0** | 0 广告/0 摘要，#4 DR 3 / 0 链 | ✅ 已上线 |
| **S1** | `/translate-medical-record` | 医疗病历与化验单 | **0** | **224** | **\$2.6–\$18.6** | 0 广告/0 摘要，#2 DR 33 / 2 链 | ✅ 已上线 |
| **A2** | `/translate-sds` | SGS / MSDS 安全数据表 | **0** | **15～22** | **\$2.4–\$45.0**（+900%） | #5 DR 27 / 0 链（低流超高客单 B2B） | ✅ 已上线（页脚底图译出 + 红章无损） |
| **B2** | `/translate-research-paper` | 双栏学术论文与公式 | 低 | **100～300（估）** | 中 | 吃双栏/公式订阅复购盘 | ✅ 已上线 |

### B. 必补 4 个高流痛点母题（Phase 2A · 冲 \$3,000/月 核心增量）

| 优先级 | 规划 Slug | 主攻词 + 融合词 | Ahrefs KD | 单页月流参考 | CPC (USD) | SERP 实测证据（为什么必做） | 对应 FidelPDF 真护城河 |
| :-: | :--- | :--- | :-: | :-: | :-: | :--- | :--- |
| **🔥 S0** | `/translate-large-pdf` | `translate large pdf` + `over 10mb` / `long pdf` / `pdf book` | **5** | **1,000+** | \$0.54–\$3.02 | **0 广告**；#3 纯新站 `pdf-translate.com`（DR 0/UR 0/2 链）单页吃 1K+ | 无 DeepL 5MB / Google 10MB 限制；两阶段快启 + 章节术语一致 |
| **S1** | `/translate-scanned-document` | `translate scanned document` + `scanned pdf` / `ocr pdf` | **1**（德）<br>19（英） | **130～5.3K** | \$0.20–\$2.92 | 德语 `gescannte pdf` **KD 1/0 广告**；英文 #2/#3 为 Reddit（UR 0） | Pass 5 视觉融合 + 拍照拉正 + 红章/手签/防伪纹零损伤 |
| **S1** | `/translate-menu` | `menu translation` + `restaurant menu pdf` | **6** | **88～132** | \$0.38–\$1.80 | **0 广告/0 摘要**；#1 为 DR 0 独立小站，#5 沉浸式翻译 | 复杂价格列对齐 + 菜品底图无损 + 活画布拖拽微调 |
| **S1** | `/translate-pdf-keep-layout` | `translate pdf keep formatting` + `preserve layout` | **低～9** | **300～34K（大池）** | \$0.99–\$3.86 | 西语 `sin perder formato` **KD 9 / 34K 大池**；日语高付费刚需 | Pass 2–9 矢量回写 + 译后活画布（非黑盒死文件） |

> **法语单国特例页（+1 页，仅限 `/fr/`）**：`/fr/traduire-pdf-anglais-francais`（实测 **KD 6 / 0 广告 / 单页大池 4,800～13,000 月流**，UR 仅 8–9）。仅在开启 `/fr/` 时单建，**绝不**反向扩到英文语种对。

---

## 三、7 语种矩阵与非英语蓝海实测（`web/src/lib/i18n.ts` 唯一标准）

| 语种 | URL 前缀 | 状态 | 实测打穿领头词（Ahrefs 分国验证） | KD | 前排单页月流参考 | 前排门槛真相 | 定位角色 |
| :---: | :---: | :---: | :--- | :-: | :-: | :--- | :--- |
| **英文** | 无前缀 `/` | ✅ Phase 1 | `translate large pdf` / `legal` / `technical manual` | **0～6** | **92～1,000+** | 0 广告；大文件页 DR 0 站单页吃 1,000+ | 全球主站 + 高客单主力 |
| **德语** | `/de/` | ✅ Phase 1 | `gescannte pdf übersetzen`（扫描）<br>`große pdf übersetzen`（大文件） | **1**<br>**3** | **131**<br>**3,400** | 0 广告；前 4 仅 0–2 链<br>0 广告；#4 仅 1 链吃 3.4K，`linnk.ai` 上前 5 | 欧洲最高客单蓝海 |
| **日语** | `/ja/` | ✅ Phase 1 | `pdf 翻訳 レイアウト そのまま` / `スキャン pdf 翻訳` | **低** | **中高（高付费）** | CPC \$0.99–\$3.86，极强月订与手册/论文付费意愿 | 亚洲高留存订阅市场 |
| **中文** | `/zh/` | ✅ Phase 1 | 面向国内出海企业 / 跨境卖家 / 留学签证转化 | — | 品牌与转化池 | 承接外贸画册、操作手册、银行流水、成绩单主力转化 | 品牌与高转化直达页 |
| **韩语** | `/ko/` | 📅 Phase 2B | `대용량 pdf 번역` / `스캔 pdf 번역` | **0** | **190+** | 0 广告；前 4 全 0–1 链，`linnk.ai/ko` UR 0 上首页 | DR 0 最快出词市场 |
| **法语** | `/fr/` | 📅 Phase 2B | `traduire pdf anglais français` / `pdf scanné` | **6** | **4,800～13,000** | 0 广告；UR 仅 8–9，Google 仅 2 链占 #3 | 欧语系大流量池 |
| **西语** | `/es/` | 📅 Phase 2B | `traducir pdf grande` / `sin perder formato` | **6 / 9** | **2,300～34,000** | 0 广告；#2 Smartcat 0 链、iLovePDF 仅 10 链 | 欧美+拉美最大流量池 |

---

## 四、\$3,000/月 变现倒推（基于 73 页海外 Google 核心盘）

| 阵地 | 页数 | 目标单页月流（均值） | 6–9 个月保守合计自然月流 | 综合付费转化 | 混合客单 / ARPU | 预估月收入 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| 英文 12 页（含 `large pdf` + 11 个垂直/痛点页） | 12 页 | **180～290 / 页** | 2,200～3,500 | 2.5%～3.5% | \$28（大文件/手册/合同拉高） | \$1,500～\$3,400 |
| 非英语 5 国 61 页（`de/ja/ko/fr/es`） | 61 页 | **70～125 / 页** | 4,300～7,500 | 2.0%～2.5% | \$20（\$19–\$29 月订 + 按页大包） | \$1,700～\$3,700 |
| **海外 Google 核心盘合计（另含 12 页 `/zh/` 增量）** | **73 页** | **90～150 / 页** | **6,500～11,000** | **~2.5%** | **\$22～\$26** | **\$3,200～\$7,100/月** |

> 即使仅达成保守下限（6,000 精准月流 × 2.5% 转化 × \$22 混合客单），月收入即可稳定跨过 **\$3,300/月**。

---

## 五、红线与排雷清单（严禁任何人回流建页）

1. **英文通用语种对（KD 21～36 血海，DR < 25 严禁碰）**：`translate spanish/german/french/chinese/arabic pdf to english` 被 Canva / Adobe / iLovePDF / Smallpdf 通用页通吃。
2. **政府身份证件与强公证章覆写（合规风控红线）**：`drivers license`、`birth/marriage/divorce certificate`、`passport`、`apostille` —— 触碰伪造证件风控且移民局强制人工公证签章，**全站文案与 SEO 页一律禁做**。
3. **药监强制人工合规招标词（伪高 CPC）**：`medical device`、`ifu`、`pharmaceutical`、`clinical trial` —— 实际为 FDA/MDR 人工外包招标，自助 SaaS 无法成交。
4. **语义错位 / 官网霸屏 / 流量过薄词**：`financial statement translation`（外币折算，PwC 霸屏）、`translate patent`（EPO/WIPO 霸屏）、`invoice translation`（#1 仅 19 月流，融入 FAQ 即可）、泛词 `translate pdf`（-90% / \$0.02）。
5. **命名铁律**：垂直文档主词 H1 与新 Slug **不乱加 `pdf` 后缀**（实测加后缀搜量骤降；功能痛点词如 `translate large pdf` 为自然搜法除外）。

---

## 六、技术架构、运维后台与防 Thin Content 铁律

### 1. 唯一渲染架构（旧 `marketing/seo/` 静态 HTML 已退役）
- **运行栈**：`Next.js App Router`（[web/src/app/[locale]/[slug]/page.tsx](file:///d:/personal-project/fidelPDF/web/src/app/%5Blocale%5D/%5Bslug%5D/page.tsx)）全量 **SSG / ISR 静态直出**，HTML 源码零客户端闪烁、完整 `<title>` / `<meta>` / Canonical / `hreflang`（`en`/`zh-CN`/`ja`/`de` + `x-default`）/ `SoftwareApplication` & `FAQPage` JSON-LD / 自动 `sitemap.xml` 与 `robots.txt`。
- **未来运维后台（`/admin`）无缝接入不伤 SEO**：内容读取已统一收敛到服务端仓库 [web/src/lib/contentStore.ts](file:///d:/personal-project/fidelPDF/web/src/lib/contentStore.ts)；未来后台（管支付退款、基础配置、转化统计与场景样张发布）更新内容后，仅需调用 [api/ops/revalidate](file:///d:/personal-project/fidelPDF/web/src/app/api/ops/revalidate/route.ts) 按需触发 ISR 重生成静态 HTML，**严禁改回纯客户端 `useEffect` 拉取内容**。
- **路由与跳转**：英文无前缀（`/`、`/translate-brochure`），其他语种带前缀（`/zh/`、`/ja/`、`/de/`）；上线生产域名时为 `/translate-bank-statement` 配置对 `/translate-bank-statement-pdf` 的 `301` 规范跳转（或择机统一 slug 并做反向 301）。

### 2. 防 Thin Content 铁律（每页必须具备 5 项真差异化区块）
1. **首屏 1 次点击直传 + 免登录前 3 页快启**：直接带当前场景 `preset` 与默认目标语种，0 弹窗阻断、支持全屏拖放，首屏 3 页秒出预览（统一口径为 **前 3 页**，废除旧文档“前 2 页”）。
2. **零裁切整页真对比样张**：每个场景配置专属真文档对比图（竖版默认整页左右对照、横版默认整页卷帘对比 + 200% 全屏检视），**上线前必须逐张肉眼验收零重影、零漏译、红章/二维码无损**。
3. **痛点参数对照表（`VsComparisonSection`）**：直击该场景下通用翻译工具的真实崩版点（如大文件 5MB/10MB 上限、表格错位、红章擦破、黑盒不可微调）。
4. **3 步工作流与信任条（`WorkflowStepsSection` + `TrustStrip`）**：强调 24 小时自动粉碎与矢量/活画布精修。
5. **6 条以上场景专属 FAQ + `FAQPage` JSON-LD**：DE/JA/FR/ES/KO 必须地道母语重写（含当地高频文档与合规表述），严禁生硬机翻。

---

## 七、执行排期与文档治理规范

1. **Wave 1（已完成 ✅）**：Next.js 主站 + 工作台 + `8 母题 × 4 语 = 32` 场景 SSG 页（含 Plan A 宣传语、1 次点击上传、零裁切 Hero 与完整 CRO/JSON-LD 模块）。
2. **Wave 2A（下一阶段 🔜）**：在 `web/src/content/seo/` 新增 **4 个高流痛点母题**（优先顺序：`translate-large-pdf` → `translate-scanned-document` → `translate-pdf-keep-layout` → `translate-menu`），补齐至 **48 页（12×4）** 并配齐真实前后对比图。
3. **Wave 2B（国际化放量 📅）**：在 `web/src/lib/i18n.ts` 与 `web/src/messages/` 接入 **`ko` / `fr` / `es`** 3 语并补建法语特例页 `/fr/traduire-pdf-anglais-francais`，达满配 **85 页（海外 Google 核心盘 73 页）**。
4. **Wave 3（冷启动外链拉权重 🚀）**：Product Hunt、Show HN、AI 导航站收录 + Reddit 精准痛点帖（重点承接 `translate large pdf` 与 `translate scanned document` 前排 Reddit 词），把域名从 DR 0 拉至 DR 15～25。
5. **文档治理铁律**：后续任何增减母题、调整语种、变更 URL Slug 或更新 KD 数据，**只修改本文件（`marketing/SEO_SSOT.md`）**，禁止另起新策略文档造成多头口径。
