import type { ScenarioCategory } from "@/content/seo";
import type { Locale } from "@/lib/i18n";

export interface MarketingCroCopy {
  heroTabs: Record<string, string>;
  galleryFilters: Record<ScenarioCategory, string>;
  dropOverlayTitle: string;
  dropOverlaySub: string;
  fullscreenBtn: string;
  inlineHint: string;
  targetLangAria: string;
  trustBadges: string[];
  workflowTitle: string;
  workflowSteps: { num: string; title: string; desc: string }[];
  vsTitle: string;
  vsSub: string;
  vsCols: [string, string, string];
  vsRows: [string, string, string][];
  universalFaqs: { q: string; a: string }[];
}

const EN_MKT: MarketingCroCopy = {
  heroTabs: {
    "translate-brochure": "Brochures & Catalogs",
    "translate-large-pdf": "Impact Reports & Large PDFs",
    "translate-technical-manual": "Technical Manuals",
    "translate-legal-document": "Legal Documents",
    "translate-diploma": "Diplomas & Transcripts",
    "translate-medical-record": "Medical Records",
    "translate-bank-statement": "Bank Statements",
  },
  galleryFilters: {
    all: "All Benchmarks",
    brochure: "Brochures",
    manual: "Manuals & SDS",
    finance: "Bank Statements",
    certificate: "Certificates & Papers",
    legal_med: "Contracts & Medical",
  },
  dropOverlayTitle: "Drop your PDF to start instant translation",
  dropOverlaySub: "No sign-up required · First 3 pages appear in seconds",
  fullscreenBtn: "Fullscreen 200% Compare",
  inlineHint: "Drag divider to compare pixel-for-pixel",
  targetLangAria: "Target translation language",
  trustBadges: [
    "Auto-deleted after 24h",
    "Numbers, IBANs & Seals 100% Locked",
    "Mono / Dual-Side / Alt Export",
    "19+ Languages & Scans",
  ],
  workflowTitle: "From raw PDF to publish-ready translation in 3 steps",
  workflowSteps: [
    { num: "01", title: "1-Click Upload or Drop", desc: "Pick your target language and drop any native PDF, scan, or design export — no login required." },
    { num: "02", title: "First 3 Pages in Seconds", desc: "Fast-Start translates and renders pages 1–3 immediately while longer documents finish in parallel." },
    { num: "03", title: "Polish Final 5% & Export", desc: "Click any box to tweak text, size, or alignment on the live canvas, then export Mono or Side-by-Side PDF." },
  ],
  vsTitle: "Ordinary PDF translators vs. FidelPDF",
  vsSub: "Why teams stop wasting hours rebuilding broken layouts in Word or InDesign.",
  vsCols: ["Capability", "Generic PDF-to-Word Tools", "FidelPDF Engine"],
  vsRows: [
    ["Complex Tables & Columns", "Columns collapse, numbers shift across cells", "Pixel-aligned grid preservation + adaptive cell fitting"],
    ["Numbers, Codes & Seals", "LLM alters amounts/GPAs; stamps get erased or smeared", "Auto-locked numbers & codes; red stamps on top overlay"],
    ["Scans & Security Watermarks", "Giant broken watermark noise & ghost double text", "Low-alpha watermark filtering + texture-preserving inpaint"],
    ["Fixing the Final 5%", "Static black-box output — redo from scratch", "Live WYSIWYG canvas + guided Review Queue + 1-click export"],
  ],
  universalFaqs: [
    { q: "Are my uploaded PDFs private and automatically deleted?", a: "Yes. Every job runs in an isolated workspace and is automatically purged after 24 hours, or you can delete any task immediately from your History panel." },
    { q: "Does it support scanned PDFs and mobile phone photos?", a: "Yes. FidelPDF automatically detects scanned or outlined pages, runs layout-aware OCR and local background inpainting, and preserves table lines and red stamps." },
    { q: "Can I edit wording or font sizes after translation?", a: "Yes. Every text block opens directly on the live canvas—drag, resize, change font size/bold/color, retranslate a single paragraph, or hold Space to peek the original." },
    { q: "Do I need to pay or register before seeing the quality?", a: "No. Preview the first 3 pages completely free without creating an account. Sign in only when exporting the final PDF or unlocking page 4 onward." },
  ],
};

const ZH_MKT: MarketingCroCopy = {
  heroTabs: {
    "translate-brochure": "外贸画册",
    "translate-large-pdf": "年度报告 · 大文件",
    "translate-technical-manual": "产品说明书",
    "translate-legal-document": "法律合同",
    "translate-diploma": "学历与成绩单",
    "translate-medical-record": "医疗与化验单",
    "translate-bank-statement": "银行流水",
  },
  galleryFilters: {
    all: "全部场景",
    brochure: "海外宣传册",
    manual: "手册与 SDS",
    finance: "银行流水",
    certificate: "证书与论文",
    legal_med: "合同与医疗",
  },
  dropOverlayTitle: "松手立即开始像素级高保真翻译",
  dropOverlaySub: "无需注册登录 · 长文档前 3 页秒出预览",
  fullscreenBtn: "全屏 200% 检视",
  inlineHint: "左右拖动中线，逐像素对比原稿与译文",
  targetLangAria: "选择目标翻译语言",
  trustBadges: [
    "24 小时自动销毁保护隐私",
    "金额/编号/红章 100% 锁定",
    "单语 / 双语对照 / 交替页导出",
    "支持 19+ 语种与扫描件",
  ],
  workflowTitle: "3 步完成高保真交付，告别排版返工",
  workflowSteps: [
    { num: "01", title: "一键上传或拖入 PDF", desc: "选定目标语言后直接上传任意原生 PDF、扫描件或设计稿，全程免登录。" },
    { num: "02", title: "前 3 页首屏秒级呈现", desc: "长文档优先解析并翻译前 3 页立即预览，剩余页面后台并行处理无需干等。" },
    { num: "03", title: "活画布精修最后 5% 并导出", desc: "译文框即点即改、拖拽扩宽、微调字号，一键导出单语或左右双语对照 PDF。" },
  ],
  vsTitle: "普通 PDF 翻译工具 vs FidelPDF",
  vsSub: "为什么出海团队、留学与签证客户不再把时间耗在 Word / InDesign 二次返工上。",
  vsCols: ["核心维度", "传统转 Word / 在线工具", "FidelPDF 保真引擎"],
  vsRows: [
    ["多栏画册与密集表格", "跨栏错位、表列崩坏、文字盖住配图", "视觉版面融合 + 窄格自适应排版，原貌 1:1 对齐"],
    ["金额、型号与红章签名", "大模型误改数字/金额；公章被抹白或染色", "纯数字/型号自动锁定；红章与手写签名独立顶层保护"],
    ["扫描件与防伪水印", "斜水印炸成 60pt 黑字；转曲字叠影重重", "低透明度防伪水印过滤 + 保留纸面纹理的局部无痕擦除"],
    ["最后 5% 细节精修", "黑盒静态死文件，出错只能全部重排", "译后活画布所见即所得 + 待修引导清单，30 秒修完交付"],
  ],
  universalFaqs: [
    { q: "我上传的涉密画册、流水或证件多久会被删除？", a: "所有任务均在隔离工作空间内运行，满 24 小时自动彻底清理；你也可以在「翻译历史」中一键立即粉碎删除。" },
    { q: "支持扫描件、手机拍的合同或模糊老文件吗？", a: "支持。引擎自动识别扫描页与转曲字，执行局部纸面纹理修复、表格细线保护与红章提取，不糊底、不丢线。" },
    { q: "如果个别专业术语或标题行想自己微调怎么办？", a: "工作台右侧就是实时活画布：点击任意译文块可直接改字、拖拉文本框、调整字号/加粗/配色，或单块 AI 重译。" },
    { q: "必须先注册付费才能看翻译效果吗？", a: "不用。免登录即可免费完整预览前 3 页真实排版译文，确认满意准备导出或解锁第 4 页起时再登录，当前微调 0 丢失。" },
  ],
};

const JA_MKT: MarketingCroCopy = {
  heroTabs: {
    "translate-brochure": "製品パンフレット",
    "translate-large-pdf": "年次レポート・大容量",
    "translate-technical-manual": "取扱説明書・マニュアル",
    "translate-legal-document": "契約書・法務文書",
    "translate-diploma": "卒業・成績証明書",
    "translate-medical-record": "診断書・検査表",
    "translate-bank-statement": "銀行明細",
  },
  galleryFilters: {
    all: "すべて",
    brochure: "パンフレット",
    manual: "マニュアル・SDS",
    finance: "銀行明細",
    certificate: "証明書・論文",
    legal_med: "契約・医療",
  },
  dropOverlayTitle: "PDF をドロップして即座に翻訳開始",
  dropOverlaySub: "登録不要 · 先頭3ページを数秒でプレビュー",
  fullscreenBtn: "全画面 200% 比較",
  inlineHint: "中央のバーを左右にドラッグして比較",
  targetLangAria: "翻訳先言語",
  trustBadges: [
    "24時間後に自動完全削除",
    "数値・口座・朱肉印影を完全ロック",
    "単言語 / 左右対訳 / 交互対訳出力",
    "19言語以上・スキャン対応",
  ],
  workflowTitle: "3ステップでそのまま納品できる高品質 PDF へ",
  workflowSteps: [
    { num: "01", title: "1クリック選択またはドロップ", desc: "翻訳先言語を選んで PDF やスキャンファイルを投入するだけ。登録は不要です。" },
    { num: "02", title: "先頭3ページを高速表示", desc: "長文 PDF でも先頭3ページを優先翻訳して即表示。残りのページはバックグラウンドで並列処理します。" },
    { num: "03", title: "最後の5%を微調整して書き出し", desc: "キャンバス上で文字やサイズを直感的に仕上げ、単言語・見開き対訳 PDF を即出力。" },
  ],
  vsTitle: "従来の PDF 翻訳ツール vs FidelPDF",
  vsSub: "Word や InDesign での手直し作業をゼロにする専用レイアウト保持エンジン。",
  vsCols: ["比較項目", "一般的な PDF→Word ツール", "FidelPDF エンジン"],
  vsRows: [
    ["多段組み・複雑な表", "列ズレ・文字溢れ・画像被りが多発", "視覚レイアウト融合＋自動セル組版で1:1再現"],
    ["金額・型番・公印", "数値の誤変換・朱肉印影の欠損", "数値・型番を自動ロック、印影は独立レイヤー保護"],
    ["スキャン・透かし", "透かし文字が巨大な黒ゴミ化・二重残像", "低透過透かしフィルタ＋紙質維持インペイント"],
    ["最後の5%の修正", "静的ファイル出力のみでやり直し不可", "ライブ編集キャンバス＋要確認ガイドで即修正"],
  ],
  universalFaqs: [
    { q: "アップロードした文書のプライバシーと保管期間は？", a: "隔離されたワークスペースで処理され、24時間後に自動削除されます。履歴画面から即時削除も可能です。" },
    { q: "スキャン PDF やスマホ撮影の書類も翻訳できますか？", a: "はい。スキャンやアウトライン化ページを自動検出し、罫線や赤い印影を守りながら高精度に再描画します。" },
    { q: "翻訳後に一部の表現やフォントサイズを修正できますか？", a: "可能です。ライブキャンバスで任意のブロックをクリックして直接編集・枠幅調整・部分再翻訳が行えます。" },
    { q: "品質確認のために事前の会員登録や課金は必要ですか？", a: "不要です。先頭3ページは登録なしで無料プレビューでき、書き出しや4ページ目以降の解放時のみログインが必要です。" },
  ],
};

const DE_MKT: MarketingCroCopy = {
  heroTabs: {
    "translate-brochure": "Broschüren & Kataloge",
    "translate-large-pdf": "Berichte & Große PDFs",
    "translate-technical-manual": "Technische Handbücher",
    "translate-legal-document": "Verträge & Recht",
    "translate-diploma": "Diplome & Zeugnisse",
    "translate-medical-record": "Arztbriefe & Labor",
    "translate-bank-statement": "Kontoauszüge",
  },
  galleryFilters: {
    all: "Alle Beispiele",
    brochure: "Broschüren",
    manual: "Handbücher & SDS",
    finance: "Kontoauszüge",
    certificate: "Urkunden & Paper",
    legal_med: "Verträge & Medizin",
  },
  dropOverlayTitle: "PDF hier ablegen — sofort layouttreu übersetzen",
  dropOverlaySub: "Ohne Anmeldung · Erste 3 Seiten in Sekunden",
  fullscreenBtn: "Vollbild 200% Vergleich",
  inlineHint: "Trennlinie ziehen für den 1:1-Pixelvergleich",
  targetLangAria: "Zielsprache",
  trustBadges: [
    "Automatische Löschung nach 24h",
    "Beträge, IBANs & Siegel 100 % gesperrt",
    "Mono / Nebeneinander / Alternierend",
    "19+ Sprachen & Scans",
  ],
  workflowTitle: "In 3 Schritten vom Roh-PDF zur druckreifen Übersetzung",
  workflowSteps: [
    { num: "01", title: "1-Klick-Upload oder Drag & Drop", desc: "Zielsprache wählen und beliebiges PDF oder Scan hochladen — ganz ohne Konto." },
    { num: "02", title: "Erste 3 Seiten in Sekunden", desc: "Fast-Start übersetzt Seiten 1–3 sofort, während längere Dokumente parallel im Hintergrund laufen." },
    { num: "03", title: "Letzte 5 % polieren & exportieren", desc: "Text, Schriftgröße oder Boxbreite direkt im Live-Canvas anpassen und als Mono- oder Zweisprach-PDF exportieren." },
  ],
  vsTitle: "Standard-PDF-Übersetzer vs. FidelPDF",
  vsSub: "Warum Teams keine Stunden mehr mit DTP-Nacharbeit in Word oder InDesign verlieren.",
  vsCols: ["Merkmal", "Herkömmliche PDF-zu-Word-Tools", "FidelPDF Engine"],
  vsRows: [
    ["Mehrspaltige Layouts & Tabellen", "Spalten brechen um, Text verdeckt Grafiken", "Visuelle Layout-Fusion + adaptive Zellenanpassung"],
    ["Zahlen, Codes & Stempel", "KI verändert Beträge/Noten; Stempel verschwinden", "Zahlen automatisch gesperrt; Stempel auf Top-Ebene"],
    ["Scans & Sicherheitswasserzeichen", "Riesige schwarze Wasserzeichen-Artefakte", "Low-Alpha-Filter + texturschonendes Inpainting"],
    ["Feinschliff der letzten 5 %", "Starre Black-Box-Datei ohne Korrekturmöglichkeit", "Live-WYSIWYG-Canvas + Prüf-Leiste + 1-Klick-Export"],
  ],
  universalFaqs: [
    { q: "Wie sicher sind meine Dokumente und wann werden sie gelöscht?", a: "Jeder Auftrag läuft isoliert und wird nach 24 Stunden automatisch gelöscht — oder jederzeit sofort per Klick im Verlauf." },
    { q: "Werden gescannte PDFs und Smartphone-Fotos unterstützt?", a: "Ja. Gescannte und in Pfade gewandelte Seiten werden automatisch erkannt und unter Erhalt von Linien und Stempeln neu gesetzt." },
    { q: "Kann ich Formulierungen oder Schriftgrößen nachbearbeiten?", a: "Ja. Jeder Block lässt sich direkt im Live-Canvas bearbeiten, vergrößern, neu formatieren oder gezielt neu übersetzen." },
    { q: "Muss ich mich vor dem Qualitäts-Check registrieren?", a: "Nein. Die ersten 3 Seiten sind komplett ohne Registrierung sichtbar; Anmeldung erst beim Export oder ab Seite 4." },
  ],
};

const BY_LOCALE: Record<Locale, MarketingCroCopy> = {
  en: EN_MKT,
  zh: ZH_MKT,
  ja: JA_MKT,
  de: DE_MKT,
};

export function getMarketingCroCopy(locale: Locale): MarketingCroCopy {
  return BY_LOCALE[locale] || EN_MKT;
}
