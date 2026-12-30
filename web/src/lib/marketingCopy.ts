import type { ScenarioCategory } from "@/content/seo";
import type { Locale } from "@/lib/i18n";

export interface VsComparisonRow {
  icon: "size" | "layout" | "numbers" | "scan" | "glossary" | "canvas" | "privacy";
  dim: string;
  tag: string;
  bad: string;
  goodTitle: string;
  goodDesc: string;
}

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
  vsEyebrow: string;
  vsTitle: string;
  vsSub: string;
  vsCols: [string, string, string];
  vsRows: VsComparisonRow[];
  vsMetrics: { value: string; label: string }[];
  universalFaqs: { q: string; a: string }[];
}

const EN_MKT: MarketingCroCopy = {
  heroTabs: {
    "translate-brochure": "Brochures & Catalogs",
    "translate-large-pdf": "Large PDFs · Reports",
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
  vsEyebrow: "ENGINE COMPARISON",
  vsTitle: "Ordinary PDF translators vs. FidelPDF",
  vsSub: "Why export teams, lawyers, and engineers stop rebuilding broken PDF-to-Word files from scratch.",
  vsCols: ["Capability", "Generic PDF-to-Word / Online Tools", "FidelPDF Engine"],
  vsRows: [
    {
      icon: "size",
      dim: "Large Files & Long PDFs",
      tag: "Up to 200MB · Hundreds of pages",
      bad: "Rejects files over 5MB–10MB; forces manual splitting and re-merging of long reports or manuals.",
      goodTitle: "Up to 200MB direct upload · 3-page Fast-Start",
      goodDesc: "Chunked resumable upload renders pages 1–3 in seconds while parsing the rest in parallel.",
    },
    {
      icon: "layout",
      dim: "Complex Tables & Multi-Column Spreads",
      tag: "Brochures · Manuals · Spec sheets",
      bad: "Converts PDF to Word first — columns collapse, text covers photos, and narrow cells wrap mid-word.",
      goodTitle: "Direct PDF write-back · Adaptive cell fitting",
      goodDesc: "Vision-vector fusion keeps columns, callouts, and dense specification grids aligned 1:1.",
    },
    {
      icon: "numbers",
      dim: "Numbers, Model IDs, Seals & Signatures",
      tag: "Finance · Legal · SDS · Transcripts",
      bad: "LLMs hallucinate amounts, GPAs, or CAS codes; red company stamps get erased or smeared.",
      goodTitle: "Auto-locked values · Top-layer seal protection",
      goodDesc: "Locks amounts, IBANs, SI units, and part IDs; composites red seals on top and locks ink signatures.",
    },
    {
      icon: "scan",
      dim: "Scans, Security Watermarks & Outlines",
      tag: "OCR · Parchment · Canva / Figma",
      bad: "Diagonal watermarks explode into 60pt black noise; scans get ugly white boxes and double-text ghosts.",
      goodTitle: "Watermark filtering · Texture-preserving inpaint",
      goodDesc: "Skips low-alpha security watermarks, preserves paper grain and table rules, and clears glyph ghosts.",
    },
    {
      icon: "glossary",
      dim: "Book-Wide Terminology & Structure",
      tag: "CSV Glossary · Bookmarks · Cross-page tables",
      bad: "Translates page by page in isolation — key terms drift across chapters and PDF bookmarks vanish.",
      goodTitle: "Pre-scanned glossary · Intact bookmarks",
      goodDesc: "Enforces book-wide term consistency with CSV glossaries, cross-page table headers, and TOC bookmarks.",
    },
    {
      icon: "canvas",
      dim: "Final-5% Polish & Bilingual Delivery",
      tag: "Live Canvas · Mono / Dual-Side export",
      bad: "Static black-box output — fixing one crowded title forces a full rebuild in Word or InDesign.",
      goodTitle: "Live WYSIWYG canvas · Review Queue",
      goodDesc: "Edit text, drag boxes, tweak font sizes or retranslate one block, then export Mono or Side-by-Side PDF.",
    },
    {
      icon: "privacy",
      dim: "Confidential Document Security",
      tag: "24h Auto-Shred · Zero model training",
      bad: "Free tools retain uploaded contracts or statements indefinitely and may reuse data for training.",
      goodTitle: "Isolated workspace · 24h auto-shred",
      goodDesc: "Files purge automatically after 24h or instantly in 1 click from History — never used to train models.",
    },
  ],
  vsMetrics: [
    { value: "200 MB", label: "Direct upload cap · No 5MB/10MB splitting" },
    { value: "9-Pass", label: "Compiler-grade PDF layout & write-back pipeline" },
    { value: "24h Shred", label: "Isolated workspaces · 1-click instant purge" },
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
    "translate-large-pdf": "大文件 · 年度报告",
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
  vsEyebrow: "核心能力深度对比",
  vsTitle: "普通 PDF 翻译工具 vs FidelPDF",
  vsSub: "为什么出海硬件、外贸画册、律所与留学团队，不再把时间耗在 Word / InDesign 二次返工上。",
  vsCols: ["核心维度", "传统转 Word / 普通在线工具", "FidelPDF 保真引擎"],
  vsRows: [
    {
      icon: "size",
      dim: "大文件与百页长文档",
      tag: "最高 200MB · 数百页整本直传",
      bad: "卡死在 5MB / 10MB 体积上限，百页画册和设备手册被迫手工拆 PDF、翻译后再拼接。",
      goodTitle: "最高 200MB 直传 · 前 3 页秒出预览",
      goodDesc: "自适应分片断点续传，两阶段快启让前 3 页数秒出图，后台并行解析剩余页面无需干等。",
    },
    {
      icon: "layout",
      dim: "多栏画册与密集表格",
      tag: "外贸画册 · 说明书 · 参数矩阵",
      bad: "先转 Word 再翻译，跨栏错位、窄列挤穿、译文盖住产品实拍图与爆炸图标注。",
      goodTitle: "直写 PDF 底板 · 视觉版面融合",
      goodDesc: "视觉模型定骨架隔离真表与配图，窄格自适应缩排，1:1 像素级对齐原稿版式。",
    },
    {
      icon: "numbers",
      dim: "金额、型号与红章签名",
      tag: "财务流水 · 法律合同 · SDS",
      bad: "大模型易误改金额、GPA、CAS 号与设备型号；公章被抹白留缺口，手写签名被乱译。",
      goodTitle: "纯数值/型号自动锁定 · 红章顶层回盖",
      goodDesc: "金额、日期、IBAN、型号与 SI 医学单位自动锁定；红章骑缝章提取至顶层，手写签名零损伤。",
    },
    {
      icon: "scan",
      dim: "扫描件、防伪水印与转曲字",
      tag: "视觉 OCR · Parchment · Canva/Figma",
      bad: "斜向防伪水印炸成 60pt 黑字乱码；灰底扫描件贴满突兀白块，转曲设计稿叠出双层重影。",
      goodTitle: "防伪水印过滤 · 保留纸纹无痕擦除",
      goodDesc: "自动跳过半透明防伪暗纹、按笔画局部修复纸面纹理与表格细线，彻底清除轮廓投影重影。",
    },
    {
      icon: "glossary",
      dim: "全书术语一致与跨页结构",
      tag: "CSV 术语库 · 书签目录 · 跨页续表",
      bad: "逐页孤立直译，前后专名与产品名自相矛盾；跨页续表断行乱序，原 PDF 书签目录全丢。",
      goodTitle: "全书术语预扫 · 书签与续表完整保留",
      goodDesc: "跨页抽取术语并支持 CSV 术语库强制对齐，自动继承跨页表头语义并 100% 保留目录书签。",
    },
    {
      icon: "canvas",
      dim: "最后 5% 精修与双语交付",
      tag: "译后活画布 · 单语/左右对照导出",
      bad: "输出黑盒静态死文件，只要有一处标题挤出框或术语不满意，只能回原软件全部重做。",
      goodTitle: "所见即所得活画布 · 待修清单引导",
      goodDesc: "点选即改字、拖拽扩框、微调字号或单块 AI 重译，一键导出单语覆盖、左右双语或交替页 PDF。",
    },
    {
      icon: "privacy",
      dim: "涉密商业文档安全保障",
      tag: "24h 自动粉碎 · 绝不用于训练",
      bad: "免费在线站长期留存上传的合同、标书与银行流水，隐私条款模糊且存在数据外泄风险。",
      goodTitle: "独立隔离空间 · 24h 自动物理粉碎",
      goodDesc: "任务文件隔离存储，满 24 小时自动彻底清除，亦可在历史记录一键立即销毁，绝不用于模型训练。",
    },
  ],
  vsMetrics: [
    { value: "200 MB", label: "单文件整本直传 · 告别 5MB/10MB 拆文件" },
    { value: "9-Pass", label: "编译器级 PDF 手术流水线 · 非转 Word 拼凑" },
    { value: "24h 粉碎", label: "隔离工作区自动物理销毁 · 支持一键即删" },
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
    "translate-large-pdf": "大容量 PDF · レポート",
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
  vsEyebrow: "エンジン詳細比較",
  vsTitle: "従来の PDF 翻訳ツール vs FidelPDF",
  vsSub: "Word や InDesign での手直し作業をゼロにする、専用レイアウト保持エンジンの決定的な違い。",
  vsCols: ["比較項目", "一般的な PDF→Word / オンラインツール", "FidelPDF エンジン"],
  vsRows: [
    {
      icon: "size",
      dim: "大容量・長編 PDF 対応",
      tag: "最大 200MB・数百ページ一括",
      bad: "5MB / 10MB の容量制限でエラー。長編マニュアルやカタログを手動分割して結合し直す手間が発生。",
      goodTitle: "最大 200MB 直接投入・先頭 3 ページ即表示",
      goodDesc: "チャンク分割アップロードと高速スタートで先頭 3 ページを数秒表示、残りを並列処理。",
    },
    {
      icon: "layout",
      dim: "多段組み・複雑な仕様表",
      tag: "カタログ・取扱説明書・仕様書",
      bad: "一度 Word 変換を挟むため列ズレ・文字溢れ・画像への文字被りが頻発。",
      goodTitle: "PDF 直接書き戻し・視覚レイアウト融合",
      goodDesc: "図版・表・注釈を構造認識し、狭いセルも自動最適化して原稿そのまま 1:1 再現。",
    },
    {
      icon: "numbers",
      dim: "金額・型番・朱肉印影と署名",
      tag: "銀行明細・契約書・SDS・成績表",
      bad: "AI が金額や型番・CAS 番号を書き換え、赤い公印が欠損・手書き署名が誤訳される。",
      goodTitle: "数値/型番を自動ロック・印影は最前面保護",
      goodDesc: "数値・口座番号・SI 単位を完全保護。公印は独立レイヤーで復元し、手書き署名も無傷。",
    },
    {
      icon: "scan",
      dim: "スキャン・透かし・アウトライン文字",
      tag: "OCR・防偽透かし・Canva/Figma",
      bad: "斜め透かしが巨大な黒文字ゴミ化し、スキャン紙面に不自然な白枠や二重残像が出る。",
      goodTitle: "透かし自動除外・紙質維持インペイント",
      goodDesc: "低透過透かしを除外し、紙の質感と罫線を保ちながら文字ストロークのみを自然に修復。",
    },
    {
      icon: "glossary",
      dim: "文書全体の用語統一・目次維持",
      tag: "CSV 用語集・しおり・ページまたぎ表",
      bad: "ページ単位でバラバラに翻訳され用語が揺れ、ページをまたぐ表や PDF しおりが消失。",
      goodTitle: "全ページ用語統一・しおり＆続表を維持",
      goodDesc: "文書全体から用語を抽出し CSV 用語集を適用。続表ヘッダー継承とブックマークを 100% 保持。",
    },
    {
      icon: "canvas",
      dim: "最後の 5% 微調整・対訳書き出し",
      tag: "ライブ編集キャンバス・単言語/見開き対訳",
      bad: "静的ブラックボックス出力のため、1 箇所の枠溢れでも最初からやり直しが必要。",
      goodTitle: "WYSIWYG ライブ編集・要確認ガイドバー",
      goodDesc: "画面上で直接文字編集・枠拡張・部分再翻訳でき、単言語・見開き対訳・交互対訳 PDF を即出力。",
    },
    {
      icon: "privacy",
      dim: "機密文書のセキュリティ管理",
      tag: "24 時間自動完全削除・学習利用なし",
      bad: "無料ツールでは契約書や明細の保管期間が不透明で、モデル学習へ流用される懸念がある。",
      goodTitle: "隔離ワークスペース・24 時間自動物理削除",
      goodDesc: "24 時間後に自動削除されるほか履歴画面から 1 クリック即時消去可能。AI 学習には一切不使用。",
    },
  ],
  vsMetrics: [
    { value: "200 MB", label: "分割不要でそのままアップロード（5MB/10MB 制限なし）" },
    { value: "9-Pass", label: "Word 変換に頼らないコンパイラ型 PDF 直接再構築" },
    { value: "24h 削除", label: "隔離処理・自動完全消去＆1クリック即時破棄" },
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
    "translate-large-pdf": "Große PDFs · Berichte",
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
  vsEyebrow: "ENGINE-VERGLEICH",
  vsTitle: "Standard-PDF-Übersetzer vs. FidelPDF",
  vsSub: "Warum Export-Teams, Kanzleien und Ingenieure keine Stunden mehr in Word oder InDesign nacharbeiten.",
  vsCols: ["Merkmal", "Herkömmliche PDF-zu-Word-Tools", "FidelPDF Engine"],
  vsRows: [
    {
      icon: "size",
      dim: "Große & mehrhundertseitige PDFs",
      tag: "Bis 200 MB · Ohne Aufteilen",
      bad: "Scheitern an 5-MB- oder 10-MB-Limits und zwingen zum manuellen Zerschneiden langer Handbücher.",
      goodTitle: "Direkt-Upload bis 200 MB · 3-Seiten-Schnellstart",
      goodDesc: "Chunked Upload mit Wiederaufnahme zeigt Seiten 1–3 sofort, während der Rest parallel verarbeitet wird.",
    },
    {
      icon: "layout",
      dim: "Mehrspaltige Layouts & dichte Tabellen",
      tag: "Broschüren · Handbücher · Datenblätter",
      bad: "Konvertieren erst nach Word — Spalten brechen um, Text überdeckt Fotos und schmale Zellen laufen über.",
      goodTitle: "Direktes PDF-Zurückschreiben · Adaptive Zellen",
      goodDesc: "Visuelle Layout-Fusion trennt Tabellen sauber von Grafiken und erhält jedes Raster 1:1.",
    },
    {
      icon: "numbers",
      dim: "Beträge, Codes, Stempel & Signaturen",
      tag: "Finanzen · Verträge · SDB · Zeugnisse",
      bad: "KI verfälscht Beträge, Noten oder CAS-Nummern; rote Stempel verschwinden und Signaturen werden übersetzt.",
      goodTitle: "Zahlen automatisch gesperrt · Siegel obenauf",
      goodDesc: "Sperrt Beträge, IBANs, SI-Einheiten und Artikelnummern; setzt Siegel auf Top-Ebene und schützt Signaturen.",
    },
    {
      icon: "scan",
      dim: "Scans, Wasserzeichen & Pfadschriften",
      tag: "OCR · Sicherheitsdruck · Canva / Figma",
      bad: "Schräge Wasserzeichen werden zu 60-pt-Textmüll; Scans erhalten grobe weiße Kästen und Doppeltext-Geister.",
      goodTitle: "Wasserzeichen-Filter · Textur-Inpainting",
      goodDesc: "Überspringt Low-Alpha-Wasserzeichen, bewahrt Papiertextur sowie Linien und beseitigt Pfad-Schatten.",
    },
    {
      icon: "glossary",
      dim: "Buchweite Terminologie & Struktur",
      tag: "CSV-Glossar · Lesezeichen · Fortsetzungstabellen",
      bad: "Übersetzt Seite für Seite isoliert — Fachbegriffe schwanken zwischen Kapiteln und Lesezeichen gehen verloren.",
      goodTitle: "Buchweites Glossar · Intakte Lesezeichen",
      goodDesc: "Erzwingt einheitliche Fachterminologie per CSV-Glossar, vererbt Tabellenköpfe und erhält das Inhaltsverzeichnis.",
    },
    {
      icon: "canvas",
      dim: "Feinschliff der letzten 5 % & Export",
      tag: "Live-Canvas · Mono / Zweisprach-PDF",
      bad: "Starre Black-Box-Datei — schon eine zu lange Überschrift erfordert kompletten Neuaufbau.",
      goodTitle: "Live-WYSIWYG-Canvas · Prüf-Leiste",
      goodDesc: "Text direkt bearbeiten, Boxen verbreitern oder Absatz neu übersetzen — Export als Mono- oder Zweisprach-PDF.",
    },
    {
      icon: "privacy",
      dim: "Datenschutz für vertrauliche Dokumente",
      tag: "24h-Auto-Löschung · Kein KI-Training",
      bad: "Kostenlose Dienste speichern Verträge unklar lange und nutzen Daten teils für Modelltraining.",
      goodTitle: "Isolierte Sandbox · 24h-Löschung & 1-Klick-Shred",
      goodDesc: "Automatische physische Löschung nach 24 Stunden oder sofort per Klick im Verlauf — niemals für Training.",
    },
  ],
  vsMetrics: [
    { value: "200 MB", label: "Direkt-Upload ohne 5-MB-/10-MB-Teilung" },
    { value: "9-Pass", label: "Compiler-Pipeline direkt auf PDF-Ebene" },
    { value: "24h Shred", label: "Isolierte Verarbeitung & sofort löschbar" },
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
