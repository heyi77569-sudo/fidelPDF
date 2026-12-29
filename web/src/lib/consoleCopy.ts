import type { Locale } from "@/lib/i18n";

export interface ConsoleCopy {
  historySub: string;
  refresh: string;
  noJobs: string;
  openBtn: string;
  glossaryActive: (jobId: string, lang: string) => string;
  glossaryEmptyJob: string;
  addTerm: string;
  saveBtn: string;
  saving: string;
  savedCount: (n: number) => string;
  saveFailed: string;
  noGlossary: string;
  srcTermPlaceholder: string;
  dstTermPlaceholder: string;
  billingEyebrow: string;
  creditsRemaining: (n: number) => string;
  guestPreviewTitle: string;
  signedInMeta: (email: string, plan: string) => string;
  guestBillingSub: string;
  signInTopUp: string;
  checkoutBtn: string;
  plans: { name: string; price: string; badge: string; feats: string[] }[];
  usageTitle: string;
  usageStats: { jobs: string; pages: string; langs: string; fastStart: string; fastVal: string };
  apiBadge: string;
  apiTitle: string;
  apiDesc: string;
  splitView: string;
  sliderView: string;
  translatingPage: (p: number) => string;
  uploadingPdf: string;
  translationComplete: string;
  retranslatingPage: (p: number) => string;
  retranslatedPage: (p: number) => string;
  exportingPdf: string;
  exportFailed: string;
  exportedPdf: (name: string) => string;
  loadedJob: (id: string, pages: number) => string;
  loadJobFailed: (id: string) => string;
  switchLangFailed: string;
  undo: string;
  redo: string;
  peekSpace: string;
  fitZoom: string;
  aiNotePlaceholder: string;
  clearBg: string;
  unsavedHint: string;
  dropAnywhere: string;
  sameLangBanner: (lang: string) => string;
  quickSwitchBtn: (targetLabel: string) => string;
}

const EN_COPY: ConsoleCopy = {
  historySub: "24h TTL auto-cleanup · Click any task to reopen on the live canvas",
  refresh: "Refresh",
  noJobs: "No translation jobs yet. Upload a PDF in Translate to start.",
  openBtn: "Open",
  glossaryActive: (id, l) => `Active job ${id} (${l.toUpperCase()})`,
  glossaryEmptyJob: "Open or translate a document to edit its live glossary.",
  addTerm: "Add Term",
  saveBtn: "Save",
  saving: "Saving…",
  savedCount: (n) => `Saved ${n} terms ✓`,
  saveFailed: "Save failed",
  noGlossary: "No glossary entries yet.",
  srcTermPlaceholder: "Source term",
  dstTermPlaceholder: "Target translation",
  billingEyebrow: "Credits & Billing",
  creditsRemaining: (n) => `${n} Pages Remaining`,
  guestPreviewTitle: "Guest Preview · First 3 Pages Free",
  signedInMeta: (email, plan) => `Signed in as ${email} (${plan.toUpperCase()})`,
  guestBillingSub: "Sign in to manage credits, top up page packs, and download invoices.",
  signInTopUp: "Sign in to Top Up",
  checkoutBtn: "Buy with Creem",
  plans: [
    { name: "Starter Pack · 15 Credits", price: "$4.99", badge: "One-time", feats: ["Never expires · zero subscription", "1 pt vector · 2 pt scan · 0 pt blank", "Live canvas + dual_side export"] },
    { name: "Pro Pack · 80 Credits", price: "$14.99", badge: "Popular", feats: ["Never expires · zero subscription", "Custom page-range unlock", "Red seal & LaMa inpaint included"] },
    { name: "Volume Pack · 350 Credits", price: "$49", badge: "Best Rate", feats: ["Lowest $0.14/pt rate", "Large 500+ page PDFs", "24h auto physical shredding"] },
  ],
  usageTitle: "Usage Statistics",
  usageStats: { jobs: "Total Jobs (24h Workspace)", pages: "Pages Processed", langs: "Target Languages Used", fastStart: "Fast-Start Preview", fastVal: "Pages 1–3" },
  apiBadge: "Coming Soon · Phase 3",
  apiTitle: "FidelPDF Developer API",
  apiDesc: "Programmatic REST & Webhook API for automated batch PDF translation, glossary sync, and layout-preserving export.",
  splitView: "Split",
  sliderView: "Slider",
  translatingPage: (p) => `P${p} · Translating…`,
  uploadingPdf: "Uploading PDF…",
  translationComplete: "Translation complete · Click any block to polish",
  retranslatingPage: (p) => `Retranslating P${p}…`,
  retranslatedPage: (p) => `P${p} retranslated ✓`,
  exportingPdf: "Exporting PDF…",
  exportFailed: "Export failed",
  exportedPdf: (name) => `Exported ${name} ✓`,
  loadedJob: (id, pages) => `Loaded ${id} (${pages} pages)`,
  loadJobFailed: (id) => `Job ${id} has no translated IR yet`,
  switchLangFailed: "Switch language failed",
  undo: "Undo",
  redo: "Redo",
  peekSpace: "Original",
  fitZoom: "Fit",
  aiNotePlaceholder: "AI instruction...",
  clearBg: "Clear BG",
  unsavedHint: "Unsaved edit",
  dropAnywhere: "Drop PDF to translate in a new job",
  sameLangBanner: (l) => `Source and target languages are both "${l.toUpperCase()}". Switch target language to translate:`,
  quickSwitchBtn: (t) => `Translate to ${t}`,
};

const ZH_COPY: ConsoleCopy = {
  historySub: "24 小时自动清理 · 点击任意任务即可重新打开实时画布精修",
  refresh: "刷新",
  noJobs: "暂无翻译历史。在「文档翻译」上传 PDF 即可开始。",
  openBtn: "打开",
  glossaryActive: (id, l) => `当前任务 ${id}（${l.toUpperCase()}）`,
  glossaryEmptyJob: "请先打开或翻译一份文档，再编辑其专属术语表。",
  addTerm: "新增术语",
  saveBtn: "保存",
  saving: "保存中…",
  savedCount: (n) => `已保存 ${n} 条术语 ✓`,
  saveFailed: "保存失败",
  noGlossary: "当前文档暂无术语条目。",
  srcTermPlaceholder: "原文术语",
  dstTermPlaceholder: "目标译法",
  billingEyebrow: "页数余额与账单",
  creditsRemaining: (n) => `剩余 ${n} 页额度`,
  guestPreviewTitle: "访客体验 · 前 3 页免费精修预览",
  signedInMeta: (email, plan) => `已登录 ${email}（${plan.toUpperCase()}）`,
  guestBillingSub: "登录后可管理页数额度、购买页数包并下载发票。",
  signInTopUp: "登录并充值",
  checkoutBtn: "立即购买点数包",
  plans: [
    { name: "轻享包 · 15 点", price: "$4.99", badge: "单次小额", feats: ["永久有效 · 无订阅续费", "纯文字 1 点/页 · 扫描 2 点/页", "含活画布精修与双语对照导出"] },
    { name: "专业包 · 80 点", price: "$14.99", badge: "主推高性价比", feats: ["永久有效 · 支持自选页码解锁", "支持 19 语种与扫描件", "含红章提取与 LaMa 擦除"] },
    { name: "高频大包 · 350 点", price: "$49", badge: "最低单价", feats: ["单价低至 $0.14/点", "支持 500+ 页大部头 PDF", "24 小时物理粉碎保护隐私"] },
  ],
  usageTitle: "使用统计",
  usageStats: { jobs: "24 小时任务数", pages: "已处理总页数", langs: "已用目标语种", fastStart: "首屏快启预览", fastVal: "前 1–3 页" },
  apiBadge: "敬请期待 · Phase 3",
  apiTitle: "FidelPDF 开发者 API",
  apiDesc: "提供 REST 与 Webhook 编程接口，支持批量保版式 PDF 翻译、术语表同步与自动化导出。",
  splitView: "左右对照",
  sliderView: "卷帘对比",
  translatingPage: (p) => `第 ${p} 页 · 翻译中…`,
  uploadingPdf: "正在上传并解析 PDF…",
  translationComplete: "翻译完成 · 点击画布任意块即可精修",
  retranslatingPage: (p) => `正在重译第 ${p} 页…`,
  retranslatedPage: (p) => `第 ${p} 页已重译 ✓`,
  exportingPdf: "正在导出保版式 PDF…",
  exportFailed: "导出失败",
  exportedPdf: (name) => `已导出 ${name} ✓`,
  loadedJob: (id, pages) => `已打开 ${id}（共 ${pages} 页）`,
  loadJobFailed: (id) => `任务 ${id} 尚未生成译文结果`,
  switchLangFailed: "切换语种翻译失败",
  undo: "撤销",
  redo: "重做",
  peekSpace: "看原文",
  fitZoom: "适应",
  aiNotePlaceholder: "输入重译要求…",
  clearBg: "清底色",
  unsavedHint: "未保存修改",
  dropAnywhere: "松手立即新建翻译任务",
  sameLangBanner: (l) => `检测到源文档与目标语言均为「${l.toUpperCase()}」，如需翻译请切换目标语种：`,
  quickSwitchBtn: (t) => `一键译为 ${t}`,
};

const JA_COPY: ConsoleCopy = {
  historySub: "24時間で自動削除 · タスクをクリックして編集キャンバスを再開",
  refresh: "更新",
  noJobs: "翻訳履歴はまだありません。文書翻訳から PDF をアップロードしてください。",
  openBtn: "開く",
  glossaryActive: (id, l) => `対象ジョブ ${id}（${l.toUpperCase()}）`,
  glossaryEmptyJob: "用語集を編集するには文書を開くか翻訳してください。",
  addTerm: "用語を追加",
  saveBtn: "保存",
  saving: "保存中…",
  savedCount: (n) => `${n} 件の用語を保存しました ✓`,
  saveFailed: "保存に失敗しました",
  noGlossary: "用語集はまだ空です。",
  srcTermPlaceholder: "原文用語",
  dstTermPlaceholder: "訳語",
  billingEyebrow: "クレジット・請求",
  creditsRemaining: (n) => `残り ${n} ページ`,
  guestPreviewTitle: "ゲスト体験 · 最初の 3 ページ無料",
  signedInMeta: (email, plan) => `${email} でログイン中（${plan.toUpperCase()}）`,
  guestBillingSub: "ログインするとクレジット管理・ページパック購入・領収書発行が可能です。",
  signInTopUp: "ログインしてチャージ",
  checkoutBtn: "クレジットを購入",
  plans: [
    { name: "スターター · 15 pt", price: "$4.99", badge: "買い切り", feats: ["有効期限なし・サブスクなし", "テキスト 1pt・スキャン 2pt", "編集キャンバス・見開き出力"] },
    { name: "プロパック · 80 pt", price: "$14.99", badge: "人気", feats: ["ページ範囲指定アンロック対応", "全19言語・スキャン対応", "印影保持・LaMa 消去込み"] },
    { name: "ボリューム · 350 pt", price: "$49", badge: "最安単価", feats: ["最安 $0.14/pt 単価", "500ページ超 PDF 対応", "24時間自動物理削除"] },
  ],
  usageTitle: "利用統計",
  usageStats: { jobs: "総ジョブ数（24時間）", pages: "処理ページ数", langs: "使用言語数", fastStart: "高速プレビュー", fastVal: "1〜3 ページ" },
  apiBadge: "近日公開 · Phase 3",
  apiTitle: "FidelPDF 開発者 API",
  apiDesc: "REST・Webhook API でバッチ PDF 翻訳・用語集同期・レイアウト保持エクスポートを自動化。",
  splitView: "左右比較",
  sliderView: "スライダー",
  translatingPage: (p) => `P${p} · 翻訳中…`,
  uploadingPdf: "PDF をアップロード中…",
  translationComplete: "翻訳完了 · ブロックをクリックして微調整",
  retranslatingPage: (p) => `P${p} を再翻訳中…`,
  retranslatedPage: (p) => `P${p} を再翻訳しました ✓`,
  exportingPdf: "PDF を出力中…",
  exportFailed: "出力に失敗しました",
  exportedPdf: (name) => `${name} を出力しました ✓`,
  loadedJob: (id, pages) => `${id} を読み込みました（${pages} ページ）`,
  loadJobFailed: (id) => `ジョブ ${id} の翻訳データが見つかりません`,
  switchLangFailed: "言語切替に失敗しました",
  undo: "元に戻す",
  redo: "やり直す",
  peekSpace: "原文表示",
  fitZoom: "フィット",
  aiNotePlaceholder: "再翻訳の指示…",
  clearBg: "背景解除",
  unsavedHint: "未保存",
  dropAnywhere: "PDF をドロップして新規翻訳",
  sameLangBanner: (l) => `原文と訳文がどちらも「${l.toUpperCase()}」です。言語を切り替えて翻訳できます：`,
  quickSwitchBtn: (t) => `${t} に翻訳`,
};

const DE_COPY: ConsoleCopy = {
  historySub: "24h-Automatiklöschung · Aufgabe anklicken, um sie im Live-Canvas zu öffnen",
  refresh: "Aktualisieren",
  noJobs: "Noch keine Übersetzungen. Laden Sie unter Übersetzen eine PDF hoch.",
  openBtn: "Öffnen",
  glossaryActive: (id, l) => `Aktive Aufgabe ${id} (${l.toUpperCase()})`,
  glossaryEmptyJob: "Öffnen oder übersetzen Sie ein Dokument, um das Glossar zu bearbeiten.",
  addTerm: "Begriff hinzufügen",
  saveBtn: "Speichern",
  saving: "Speichert…",
  savedCount: (n) => `${n} Begriffe gespeichert ✓`,
  saveFailed: "Speichern fehlgeschlagen",
  noGlossary: "Noch keine Glossareinträge.",
  srcTermPlaceholder: "Ausgangsbegriff",
  dstTermPlaceholder: "Zielübersetzung",
  billingEyebrow: "Guthaben & Abrechnung",
  creditsRemaining: (n) => `${n} Seiten verbleibend`,
  guestPreviewTitle: "Gastvorschau · Erste 3 Seiten kostenlos",
  signedInMeta: (email, plan) => `Angemeldet als ${email} (${plan.toUpperCase()})`,
  guestBillingSub: "Melden Sie sich an, um Guthaben zu verwalten, Seitenpakete zu kaufen und Rechnungen herunterzuladen.",
  signInTopUp: "Anmelden & aufladen",
  checkoutBtn: "Guthaben kaufen",
  plans: [
    { name: "Starter-Paket · 15 Pkt", price: "$4.99", badge: "Einmalig", feats: ["Kein Ablaufdatum · kein Abo", "1 Pkt Text · 2 Pkt Scan", "Live-Canvas + Nebeneinander-Export"] },
    { name: "Pro-Paket · 80 Pkt", price: "$14.99", badge: "Beliebt", feats: ["Eigene Seitenbereiche freischalten", "Alle 19 Sprachen & Scans", "Stempelschutz & LaMa-Inpaint"] },
    { name: "Volumen-Paket · 350 Pkt", price: "$49", badge: "Bester Wert", feats: ["Ab $0.14 pro Punkt", "Große PDFs mit 500+ Seiten", "Automatische 24h-Löschung"] },
  ],
  usageTitle: "Nutzungsstatistik",
  usageStats: { jobs: "Aufgaben (24h Workspace)", pages: "Verarbeitete Seiten", langs: "Genutzte Zielsprachen", fastStart: "Schnellstart-Vorschau", fastVal: "Seiten 1–3" },
  apiBadge: "Demnächst · Phase 3",
  apiTitle: "FidelPDF Entwickler-API",
  apiDesc: "REST- & Webhook-API für automatisierte Batch-PDF-Übersetzung, Glossar-Sync und layouttreuen Export.",
  splitView: "Geteilt",
  sliderView: "Schieberegler",
  translatingPage: (p) => `S.${p} · Übersetzt…`,
  uploadingPdf: "PDF wird hochgeladen…",
  translationComplete: "Übersetzung fertig · Block anklicken zum Feinschliff",
  retranslatingPage: (p) => `S.${p} wird neu übersetzt…`,
  retranslatedPage: (p) => `S.${p} neu übersetzt ✓`,
  exportingPdf: "PDF wird exportiert…",
  exportFailed: "Export fehlgeschlagen",
  exportedPdf: (name) => `${name} exportiert ✓`,
  loadedJob: (id, pages) => `${id} geladen (${pages} Seiten)`,
  loadJobFailed: (id) => `Aufgabe ${id} hat noch keine Übersetzung`,
  switchLangFailed: "Sprachwechsel fehlgeschlagen",
  undo: "Rückgängig",
  redo: "Wiederholen",
  peekSpace: "Original",
  fitZoom: "Anpassen",
  aiNotePlaceholder: "KI-Anweisung…",
  clearBg: "HG entfernen",
  unsavedHint: "Ungespeichert",
  dropAnywhere: "PDF ablegen für neue Übersetzung",
  sameLangBanner: (l) => `Quell- und Zielsprache sind beide „${l.toUpperCase()}“. Zielsprache wechseln zum Übersetzen:`,
  quickSwitchBtn: (t) => `Auf ${t} übersetzen`,
};

const COPY_BY_LOCALE: Record<Locale, ConsoleCopy> = {
  en: EN_COPY,
  zh: ZH_COPY,
  ja: JA_COPY,
  de: DE_COPY,
};

export function getConsoleCopy(locale: Locale): ConsoleCopy {
  return COPY_BY_LOCALE[locale] || EN_COPY;
}
