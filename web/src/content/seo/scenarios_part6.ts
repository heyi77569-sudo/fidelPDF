import type { ScenarioSpec } from "./scenarios";

export const SCENARIOS_PART6: ScenarioSpec[] = [
  {
    slug: "translate-sds",
    preset: "contract_finance",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: true,
    samples: [
      {
        id: "sds_zh",
        srcImg: "/seo/translate-sds/sds_zh_src.webp",
        dstImg: "/seo/translate-sds/sds_es_dst.webp",
        label: {
          en: "SGS Safety Data Sheet · Embedded Footer Translated, Red Seal & QR Intact (EN → ES)",
          zh: "SGS 安全技术说明书 · 底部免责图片同步译出、红章手签与二维码无损（英 → 中）",
          ja: "SGS 安全データシート・フッター画像も翻訳、印影＆QR完全保護（英 → 日）",
          de: "SGS-Sicherheitsdatenblatt · Fußzeilen-Bild übersetzt, Siegel & QR intakt (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-sds/sds_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-sds/sds_zh_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-sds/sds_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-sds/sds_ja_dst.webp", langPair: "EN → JA" },
        },
      },
    ],
    copy: {
      en: {
        title: "SDS / MSDS Safety Data Sheet Translation",
        metaTitle: "Translate SDS / MSDS PDF · Keep GHS Pictograms, CAS Numbers & Tables",
        metaDescription: "Translate 16-section GHS/REACH Safety Data Sheets (SDS/MSDS) while locking CAS/EC numbers, H/P hazard codes, and multi-page chemical composition tables.",
        badge: "CHEMICAL & GHS COMPLIANCE",
        headline: "Translate 16-section SDS / MSDS sheets with exact CAS numbers and GHS icons.",
        subheadline: "Locks CAS/UN/EC identifiers and H/P hazard codes, handles cross-page continuation tables cleanly, and enforces regulatory terminology.",
        painPoints: [
          "Automatically locks CAS numbers, UN codes, H/P statements, and exposure thresholds.",
          "Propagates column headers across multi-page chemical composition tables.",
          "Preserves GHS diamond hazard pictograms and narrow compliance table borders.",
        ],
        faqs: [
          { q: "Will CAS numbers or UN hazard codes ever be modified?", a: "No. Chemical registry codes, concentrations, and threshold measurements stay locked." },
          { q: "Can we enforce official GHS/REACH phrasing via glossary?", a: "Yes. Import a CSV glossary directly in the Glossary tab to standardize H/P terms across every SDS." },
        ],
      },
      zh: {
        title: "SDS / MSDS 化学品安全说明书翻译",
        metaTitle: "SDS / MSDS 安全技术说明书 PDF 翻译 · 保护 CAS 号、GHS 图标与跨页表",
        metaDescription: "专业 16 项 GHS/REACH 标准 SDS/MSDS 翻译。自动锁定 CAS/UN 编号与理化指标，精准处理跨页续表与危险象形图，支持术语 CSV 导入。",
        badge: "化工 · GHS 合规",
        headline: "16 项 SDS / MSDS 报告高保真翻译，CAS 号零误差、跨页成分表零错乱。",
        subheadline: "自动保护 CAS/EC/UN 编号与暴露限值，保留 GHS 红色菱形危险象形图与跨页表头语义，支持导入企业法规术语表。",
        painPoints: [
          "自动锁定 CAS 号、UN 编号、沸点/闪点与浓度百分比，杜绝合规数据出错。",
          "跨页续表自动继承首表列头语义，复杂窄列表格不穿格不截断。",
          "完整保留 GHS 危险象形图，并支持导入标准法规 CSV 术语表。",
        ],
        faqs: [
          { q: "SDS 中的 CAS 号和浓度数据会被误改吗？", a: "不会。Pass 4 自动锁定化学编号、浓度数值与理化单位，确保 100% 精准。" },
          { q: "能否导入我们公司标准的 GHS 法规术语表？", a: "可以。在工作台左侧「术语库」一键导入 CSV，全篇强制对齐。" },
        ],
      },
      ja: {
        title: "SDS / MSDS 安全データシート翻訳",
        metaTitle: "SDS / MSDS 安全データシート PDF 翻訳｜CAS番号・GHS絵表示・表を完全保持",
        metaDescription: "16項目の GHS/REACH 安全データシート（SDS）を高精度翻訳。CAS番号・UN番号・成分表・危険有害性絵表示を崩さず出力。",
        badge: "化学・GHS 法規制",
        headline: "16項目 SDS / MSDS を CAS番号・GHS絵表示・ページまたぎ表そのまま翻訳。",
        subheadline: "CAS・UN・EC 番号や濃度データを自動ロックし、複数ページにまたがる成分表の列見出しも正確に引き継ぎます。",
        painPoints: [
          "CAS番号・UN番号・濃度値・物性データを自動ロック。",
          "ページをまたぐ成分表の列ヘッダーを自動継承し、狭いセルも崩れず整形。",
          "GHS 危険有害性ピクトグラムをそのまま保持し、CSV 用語集の適用に対応。",
        ],
        faqs: [
          { q: "CAS番号や濃度表記が変わることはありますか？", a: "ありません。番号・単位・数値は翻訳前にロックされます。" },
          { q: "社内標準の GHS 用語集を反映できますか？", a: "はい、左メニューの「用語集」から CSV をインポートして全ページに適用できます。" },
        ],
      },
      de: {
        title: "SDS / Sicherheitsdatenblatt übersetzen",
        metaTitle: "Sicherheitsdatenblatt (SDB/SDS) PDF übersetzen · CAS-Nummern & GHS erhalten",
        metaDescription: "Übersetzen Sie 16-teilige REACH/GHS-Sicherheitsdatenblätter — CAS/EG-Nummern, H/P-Sätze, Gefahrenpiktogramme und mehrseitige Stofftabellen bleiben exakt.",
        badge: "CHEMIE & REACH",
        headline: "Sicherheitsdatenblätter (SDB/SDS) exakt übersetzen — CAS & GHS intakt.",
        subheadline: "Sperrt CAS-/UN-Nummern und Grenzwerte, vererbt Spaltenköpfe über Fortsetzungstabellen und erhält alle GHS-Piktogramme.",
        painPoints: [
          "Sperrt CAS-/EG-/UN-Nummern, Grenzwerte und Konzentrationsangaben automatisch.",
          "Vererbt Tabellenköpfe über mehrseitige Stoff- und Expositionslisten.",
          "Erhält GHS-Gefahrenpiktogramme und unterstützt CSV-Fachglossare.",
        ],
        faqs: [
          { q: "Bleiben CAS-Nummern und Grenzwerte unverändert?", a: "Ja — alle Stoffnummern, Messwerte und Einheiten sind automatisch gesperrt." },
          { q: "Kann ich ein eigenes REACH-Glossar importieren?", a: "Ja, direkt per CSV-Import im Tab „Glossar“ der Workbench." },
        ],
      },
    },
  },
];
