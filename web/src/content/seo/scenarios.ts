import type { Locale } from "@/lib/i18n";

export interface ScenarioSampleVariant {
  srcImg?: string;
  dstImg: string;
  langPair: string;
}

export interface ScenarioSample {
  id: string;
  srcImg: string;
  dstImg: string;
  label: Record<Locale, string>;
  byLocale?: Partial<Record<Locale, ScenarioSampleVariant>>;
}

export interface ScenarioLocalized {
  title: string;
  metaTitle: string;
  metaDescription: string;
  badge: string;
  headline: string;
  subheadline: string;
  painPoints: string[];
  supportedDocsHeading?: string;
  supportedDocs?: string[];
  faqs: { q: string; a: string }[];
}

export interface ScenarioSpec {
  slug: string;
  preset: "general" | "brochure_manual" | "academic" | "contract_finance";
  defaultTargetLang: Record<Locale, string>;
  translateImagesDefault: boolean;
  samples: ScenarioSample[];
  copy: Record<Locale, ScenarioLocalized>;
}

export const SCENARIOS: ScenarioSpec[] = [
  {
    slug: "translate-bank-statement",
    preset: "contract_finance",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: false,
    samples: [
      {
        id: "ccb",
        srcImg: "/seo/translate-bank-statement/ccb_src.webp",
        dstImg: "/seo/translate-bank-statement/ccb_dst.webp",
        label: {
          en: "China Construction Bank Statement · Red Stamp & 30-Row Table (ZH → EN)",
          zh: "美国 Truist 企业银行流水 · 余额与账号锁定（英 → 中）",
          ja: "中国建設銀行 取引明細・朱肉公印保護（中 → 英）",
          de: "China Construction Bank Kontoauszug · Stempel & Tabelle (ZH → EN)",
        },
        byLocale: {
          zh: {
            srcImg: "/seo/translate-bank-statement/truist_src.webp",
            dstImg: "/seo/translate-bank-statement/truist_dst.webp",
            langPair: "EN → ZH",
          },
        },
      },
      {
        id: "truist",
        srcImg: "/seo/translate-bank-statement/truist_src.webp",
        dstImg: "/seo/translate-bank-statement/truist_dst.webp",
        label: {
          en: "Truist Corporate Bank Statement (EN → ZH)",
          zh: "美国 Truist 企业银行流水（英 → 中）",
          ja: "米国 Truist 法人銀行明細（英 → 中）",
          de: "Truist Firmenkontoauszug (EN → ZH)",
        },
      },
      {
        id: "sbi",
        srcImg: "/seo/translate-bank-statement/sbi_src.webp",
        dstImg: "/seo/translate-bank-statement/sbi_dst.webp",
        label: {
          en: "SBI Sumishin Scanned Statement with Red Seal (JA → EN)",
          zh: "日本住信 SBI 扫描流水 + 红色公章（日 → 英）",
          ja: "住信SBIネット銀行 スキャン明細・朱肉印影保護（日 → 英）",
          de: "SBI Scan-Kontoauszug mit rotem Siegel (JA → EN)",
        },
      },
    ],
    copy: {
      en: {
        title: "Bank Statement PDF Translation",
        metaTitle: "Translate Bank Statement PDF · Keep Tables, Amounts & Stamps",
        metaDescription: "Translate native and scanned bank statements without breaking columns, balances, IBANs, or official stamps. Ideal for visa, mortgage, and audit submissions.",
        badge: "FINANCE & VISA",
        headline: "Translate bank statement PDFs with zero column shift or number errors.",
        subheadline: "Locks balances, dates, IBANs, and masked account numbers while preserving red bank stamps, slanted watermarks, and scanned paper texture.",
        painPoints: [
          "Borderless transaction tables stay aligned row-for-row with zero column bleed.",
          "Monetary amounts, dates, and account IDs are automatically locked against LLM hallucination.",
          "Handles scanned & ClearScan PDFs, red bank chops, and 90° vertical margin notes.",
        ],
        faqs: [
          { q: "Can balances or account numbers be altered during translation?", a: "No. Pure numbers, currency totals, dates, IBANs, and masked account IDs are locked in Pass 4 so original figures stay 100% untouched." },
          { q: "Does it work on scanned or photographed bank statements?", a: "Yes. FidelPDF runs adaptive paper-texture inpainting, preserves table rules, and lifts red stamps onto a top overlay layer." },
        ],
      },
      zh: {
        title: "银行流水 PDF 翻译",
        metaTitle: "银行流水 PDF 高保真翻译 · 保留表格、金额、印章与原排版",
        metaDescription: "专业银行流水与对账单 PDF 翻译。精准保留无框表格列对齐、账户余额、公章、倾斜水印与扫描纹理，适用于签证、留学与房贷审核。",
        badge: "金融 · 签证流水",
        headline: "银行流水与对账单高保真翻译，金额零错位、公章零缺口。",
        subheadline: "覆盖原生 PDF、Adobe ClearScan 与老旧灰纸扫描件。一栏一行严格对齐，金额账号自动锁定，红章独立压在译文之上。",
        painPoints: [
          "无竖线交易明细表按左右缘精准分列，绝不跨行粘连或挤穿相邻金额列。",
          "账户余额、日期、IBAN 与脱敏卡号自动锁定，杜绝大模型改错数字。",
          "支持红色方章/圆章保护、倾斜水印倾角还原与页边 90° 竖排小字识别。",
        ],
        faqs: [
          { q: "银行流水里的账号和金额会被翻译改错吗？", a: "不会。系统在翻译前自动识别并锁定纯数字、金额、日期与脱敏账号，扫描件保留原稿像素。" },
          { q: "手机拍的或老旧灰纸扫描对账单能译吗？", a: "支持。内置局部纸面纹理修复、表格细线保护与红章去染隔离，无需先转 Word。" },
        ],
      },
      ja: {
        title: "銀行取引明細 PDF 翻訳",
        metaTitle: "銀行明細・残高証明書 PDF 翻訳｜表・金額・公印をそのまま保持",
        metaDescription: "ビザ申請・留学・住宅ローン審査用の銀行取引明細 PDF をレイアウトそのままに翻訳。金額や口座番号を自動ロックし朱肉印影も保護。",
        badge: "金融・ビザ申請",
        headline: "銀行明細 PDF を列ズレゼロ・金額ロック・印影保護で翻訳。",
        subheadline: "スキャン明細や ClearScan PDF にも対応。取引一覧の列幅と朱肉公印を保ったまま、審査提出用の高品質 PDF を生成します。",
        painPoints: [
          "罫線のない取引明細も左右端揃えで正確に列分離。",
          "残高・日付・口座番号を自動ロックし、数値の誤変換を完全に防止。",
          "朱肉の銀行印や斜め透かし・ページ端の縦書き注記も崩さず保持。",
        ],
        faqs: [
          { q: "残高や口座番号が変わってしまう心配はありますか？", a: "ありません。金額・日付・口座番号は翻訳前に自動ロックされ、原本そのまま維持されます。" },
          { q: "スキャンした通帳や赤い銀行印のある明細も翻訳できますか？", a: "可能です。赤い印影は別レイヤーで保護し、表の罫線も綺麗に維持します。" },
        ],
      },
      de: {
        title: "Kontoauszug PDF übersetzen",
        metaTitle: "Kontoauszug PDF übersetzen · Tabellen, Beträge & Stempel erhalten",
        metaDescription: "Übersetzen Sie digitale und gescannte Kontoauszüge für Visum, Kredit oder Prüfung — ohne verrutschte Spalten, veränderte IBANs oder fehlende Stempel.",
        badge: "FINANZEN & VISUM",
        headline: "Kontoauszüge layouttreu übersetzen — Beträge & Stempel bleiben exakt.",
        subheadline: "Für native PDFs, ClearScan und graue Papier-Scans. Spalten bleiben zeilengetreu, Beträge & IBANs gesperrt, Stempel auf der obersten Ebene.",
        painPoints: [
          "Rahmenlose Buchungstabellen bleiben spaltengenau ohne Überlappung.",
          "Beträge, Daten, IBAN/BIC und Kontonummern werden automatisch gesperrt.",
          "Unterstützt Scans, schräge Wasserzeichen und 90°-Randvermerke.",
        ],
        faqs: [
          { q: "Können Beträge oder IBANs verändert werden?", a: "Nein. Reine Zahlen, Währungsbeträge, Daten und IBANs werden vor der KI-Übersetzung gesperrt." },
          { q: "Funktionieren auch alte Papier-Scans?", a: "Ja. Lokales Papiertextur-Inpainting erhält Linien, Hintergrund und rote Bankstempel." },
        ],
      },
    },
  },
  {
    slug: "translate-brochure",
    preset: "brochure_manual",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: true,
    samples: [
      {
        id: "yushi_p5",
        srcImg: "/seo/translate-brochure/yushi_p5_src.webp",
        dstImg: "/seo/translate-brochure/yushi_p5_es_dst.webp",
        label: {
          en: "Yushi Stone Brochure · Page 5 · Sliding Backlit Island & Spec Table (EN → ES)",
          zh: "高端透光大理石中岛画册 · 第 5 页 · 滑动岛台实景与规格表（英 → 中）",
          ja: "高級大理石アイランドカタログ・P5・スライド式アイランド＆仕様表（英 → 日）",
          de: "Luxus-Marmor-Kücheninsel Broschüre · Seite 5 · Schiebe-Insel & Tabelle (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-brochure/yushi_p5_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-brochure/yushi_p5_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-brochure/yushi_p5_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-brochure/yushi_p5_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "yushi_p1",
        srcImg: "/seo/translate-brochure/yushi_p1_src.webp",
        dstImg: "/seo/translate-brochure/yushi_p1_es_dst.webp",
        label: {
          en: "Yushi Stone Brochure · Page 1 · Two Stone Islands Cover Spread (EN → ES)",
          zh: "高端透光大理石中岛画册 · 第 1 页 · 双中岛奢石概念封面（英 → 中）",
          ja: "高級大理石アイランドカタログ・P1・2つの石材アイランド表紙（英 → 日）",
          de: "Luxus-Marmor-Kücheninsel Broschüre · Seite 1 · Titelblatt Zwei Steininseln (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-brochure/yushi_p1_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-brochure/yushi_p1_zh_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-brochure/yushi_p1_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-brochure/yushi_p1_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "yushi_p2",
        srcImg: "/seo/translate-brochure/yushi_p2_src.webp",
        dstImg: "/seo/translate-brochure/yushi_p2_es_dst.webp",
        label: {
          en: "Yushi Stone Brochure · Page 2 · Fixed Light Monolith & Specs (EN → ES)",
          zh: "高端透光大理石中岛画册 · 第 2 页 · 固定透光独石与参数表（英 → 中）",
          ja: "高級大理石アイランドカタログ・P2・固定式光のモノリス＆仕様表（英 → 日）",
          de: "Luxus-Marmor-Kücheninsel Broschüre · Seite 2 · Feste Insel & Daten (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-brochure/yushi_p2_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-brochure/yushi_p2_zh_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-brochure/yushi_p2_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-brochure/yushi_p2_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "yushi_p9",
        srcImg: "/seo/translate-brochure/yushi_p9_src.webp",
        dstImg: "/seo/translate-brochure/yushi_p9_es_dst.webp",
        label: {
          en: "Yushi Stone Brochure · Page 9 · Two-Island Spec Comparison Matrix (EN → ES)",
          zh: "高端透光大理石中岛画册 · 第 9 页 · 双方案规格对比总表（英 → 中）",
          ja: "高級大理石アイランドカタログ・P9・2モデル仕様比較表（英 → 日）",
          de: "Luxus-Marmor-Kücheninsel Broschüre · Seite 9 · Modell-Vergleichstabelle (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-brochure/yushi_p9_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-brochure/yushi_p9_zh_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-brochure/yushi_p9_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-brochure/yushi_p9_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "google_p7",
        srcImg: "/seo/translate-brochure/google_p7_src.webp",
        dstImg: "/seo/translate-brochure/google_p7_es_dst.webp",
        label: {
          en: "Google.org 2025 Impact Report · 3-Color Bento Grid (EN → ES)",
          zh: "Google.org 2025 影响力报告 · 三色 Bento 数据网格（英 → 中）",
          ja: "Google.org 2025 レポート・3色 Bento グリッド（英 → 日）",
          de: "Google.org 2025 Impact Report · 3-Farben-Bento (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-brochure/google_p7_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-brochure/google_p7_zh_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-brochure/google_p7_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-brochure/google_p7_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "google_p6",
        srcImg: "/seo/translate-brochure/google_p6_src.webp",
        dstImg: "/seo/translate-brochure/google_p6_es_dst.webp",
        label: {
          en: "Google.org 2025 Impact Report · Growth Chart & Bento Cards (EN → ES)",
          zh: "Google.org 2025 年度报告 · Bento 数据卡与趋势图（英 → 中）",
          ja: "Google.org 2025 レポート・Bento カード＆グラフ（英 → 日）",
          de: "Google.org 2025 Impact Report · Bento-Karten & Chart (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-brochure/google_p6_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-brochure/google_p6_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-brochure/google_p6_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-brochure/google_p6_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "nanlite_p1",
        srcImg: "/seo/translate-brochure/nanlite_p1_src.webp",
        dstImg: "/seo/translate-brochure/nanlite_p1_dst.webp",
        label: {
          en: "Nanlite Forza 150 Studio Lighting Product Brochure (EN → ZH)",
          zh: "Nanlite Forza 150 专业影视灯出海宣传册（英 → 中）",
          ja: "Nanlite Forza 150 撮影照明 製品パンフレット（英 → 中）",
          de: "Nanlite Forza 150 Produktbroschüre · Studio-Licht (EN → ZH)",
        },
      },
      {
        id: "google_p3",
        srcImg: "/seo/translate-brochure/google_p3_src.webp",
        dstImg: "/seo/translate-brochure/google_p3_dst.webp",
        label: {
          en: "Google.org Executive Editorial Spread · 2-Column Layout (EN → ZH)",
          zh: "Google.org 品牌画册 · 人物肖像与双栏排版（英 → 中）",
          ja: "Google.org 2段組みエディトリアル見開き（英 → 中）",
          de: "Google.org 2-Spalten-Editorial mit Porträt (EN → ZH)",
        },
      },
      {
        id: "coral",
        srcImg: "/seo/translate-brochure/coral_zh_src.webp",
        dstImg: "/seo/translate-brochure/coral_zh_dst.webp",
        label: {
          en: "Google Coral Brand Guidelines (EN → ZH)",
          zh: "Google Coral 品牌视觉规范画册（英 → 中）",
          ja: "Google Coral ブランドガイドライン（英 → 中）",
          de: "Google Coral Markenrichtlinien (EN → ZH)",
        },
      },
    ],
    copy: {
      en: {
        title: "Brochure & Catalog PDF Translation",
        metaTitle: "Translate Brochure & Catalog PDF · Keep Colors, Images & Canva Fonts",
        metaDescription: "Translate marketing brochures, product catalogs, and Canva/Figma PDF exports with zero double-text ghosts and editable callout boxes.",
        badge: "MARKETING & DESIGN",
        headline: "Translate design brochures & catalogs without destroying artwork.",
        subheadline: "Eliminates Canva/Figma outlined-glyph ghosts, protects 2-page spreads and photos, and lets you polish every callout directly on the canvas.",
        painPoints: [
          "Neutralizes outlined vector glyph shadows exported by Figma, Canva, and InDesign.",
          "Respects 2-page spread spines, colored cards, and embedded product photography.",
          "Optional image-text OCR translates labels inside product diagrams and callouts.",
        ],
        supportedDocsHeading: "Marketing Brochures & Catalogs You Can Translate",
        supportedDocs: [
          "Product Brochures & Datasheets",
          "Export Product Catalogs",
          "Company Profiles & Pitch Decks",
          "Canva & Figma PDF Exports",
          "InDesign Multi-Column Spreads",
          "Trade Show Flyers & Leaflets",
          "Brand Guidelines & Lookbooks",
          "Annual & ESG Impact Reports",
        ],
        faqs: [
          { q: "Why do Canva or Figma PDFs show double text in other tools?", a: "Design exports often paint outlined vector paths underneath text. FidelPDF detects and cleans outlined glyph ink so only crisp translated typography remains." },
          { q: "Can I adjust a headline if the translation is slightly longer?", a: "Yes—drag the box wider or nudge font size by 0.5pt directly on the live canvas." },
        ],
      },
      zh: {
        title: "外贸画册 / 宣传册翻译",
        metaTitle: "外贸画册与产品目录 PDF 翻译 · 保留彩图、色块与 Figma/Canva 排版",
        metaDescription: "专业外贸画册、品牌手册与 Canva/Figma 导出 PDF 翻译。彻底消除轮廓字重影，保护跨页中缝与高清产品图，支持画布微调。",
        badge: "外贸画册 · 品牌设计",
        headline: "外贸画册与设计稿高保真翻译，彩图零遮挡、转曲零重影。",
        subheadline: "攻克 Figma/Canva 导出 PDF 叠字顽疾，严格守护双页跨页中缝、彩色卡片底纹与嵌入式产品标注，译完可直接在画布微调。",
        painPoints: [
          "独家轮廓墨水识别与清理通道，根治设计软件导出的原文重影残留。",
          "智能识别跨页中缝与图片边界，译文绝不压到产品摄影或插画上。",
          "支持一键开启图片内文字识别，同步翻译爆炸图与产品参数标注。",
        ],
        supportedDocsHeading: "支持的外贸宣传册与设计画册类型",
        supportedDocs: [
          "外贸产品宣传册与选型手册",
          "出口商品目录 (Catalog)",
          "企业介绍册与招商画册",
          "Canva / Figma / InDesign 导出稿",
          "展会折页与宣传单页",
          "品牌视觉规范与 Lookbook",
          "年度报告与白皮书",
          "双页跨页画册与彩页",
        ],
        faqs: [
          { q: "为什么 Canva / Figma 导出的画册在别的工具里会叠字？", a: "设计导出常将文字转为填充路径或叠加投影，普通工具删不掉底字。FidelPDF 会精准剥离对应路径并经像素门禁校验。" },
          { q: "译成德语或法语后标题变长折行怎么办？", a: "可直接在右侧活画布拖动拉宽文本框或微调字号，1 秒固化导出高清印刷 PDF。" },
        ],
      },
      ja: {
        title: "パンフレット・カタログ PDF 翻訳",
        metaTitle: "カタログ・パンフレット PDF 翻訳｜Canva・Figma デザイン完全維持",
        metaDescription: "商品カタログやブランド資料 PDF をデザインそのまま翻訳。アウトライン文字の二重残像を除去し、写真や見開きレイアウトを保護。",
        badge: "カタログ・デザイン",
        headline: "デザインカタログやパンフレットをアートワークそのまま多言語化。",
        subheadline: "Canva・Figma・InDesign 書き出し特有のアウトライン残像を除去し、見開き中央や商品写真を避けて美しく再組版します。",
        painPoints: [
          "アウトライン化されたベクター文字の残像を自動検出・消去。",
          "見開き中央やカラーカード・写真領域へのテキスト侵入を防止。",
          "画像内テキスト OCR により製品図解のラベルも一括翻訳可能。",
        ],
        supportedDocsHeading: "対応するパンフレット・カタログ文書",
        supportedDocs: [
          "製品パンフレット・カタログ",
          "会社案内・営業資料",
          "Canva・Figma・InDesign 書き出し PDF",
          "展示会フライヤー・リーフレット",
          "ブランドガイドライン・ルックブック",
          "年次・統合レポート",
        ],
        faqs: [
          { q: "Canva や Figma の PDF で原文が透けて残るのはなぜ？", a: "文字がパス化されているためです。FidelPDF はパス文字も自動検出して綺麗に置換します。" },
          { q: "翻訳後に見出しが長くなった場合は？", a: "ライブキャンバス上で枠幅の調整や0.5pt単位のサイズ変更がそのまま行えます。" },
        ],
      },
      de: {
        title: "Broschüren & Kataloge übersetzen",
        metaTitle: "Broschüre & Katalog PDF übersetzen · Canva & Figma Layout erhalten",
        metaDescription: "Übersetzen Sie Produktkataloge und Design-PDFs aus Figma, Canva oder InDesign ohne Doppeltext-Geister und mit Live-Canvas-Feinschliff.",
        badge: "MARKETING & DESIGN",
        headline: "Design-Broschüren & Kataloge übersetzen, ohne Grafiken zu zerstören.",
        subheadline: "Entfernt Canva/Figma-Pfadgeister, schützt Doppelseiten-Falze sowie Produktfotos und erlaubt Feinschliff direkt im Canvas.",
        painPoints: [
          "Neutralisiert in Pfade umgewandelte Texte aus Figma, Canva & InDesign.",
          "Schützt Doppelseiten-Mitten, farbige Banner und Produktfotos.",
          "Optionale Bild-OCR übersetzt auch Beschriftungen in Produktgrafiken.",
        ],
        supportedDocsHeading: "Welche Broschüren & Kataloge Sie übersetzen können",
        supportedDocs: [
          "Produktbroschüren & Datenblätter",
          "Export- & Produktkataloge",
          "Unternehmensprofile & Präsentationen",
          "Canva-, Figma- & InDesign-PDFs",
          "Messe-Flyer & Faltblätter",
          "Markenrichtlinien & Lookbooks",
        ],
        faqs: [
          { q: "Warum erzeugen Canva/Figma-PDFs oft Doppeltext?", a: "Exportierte Pfade bleiben bei einfachen Tools stehen. FidelPDF erkennt und bereinigt sie automatisch." },
          { q: "Was tun bei langen deutschen Überschriften?", a: "Im Live-Canvas einfach die Box breiter ziehen oder die Schriftgröße feinjustieren." },
        ],
      },
    },
  },
];
