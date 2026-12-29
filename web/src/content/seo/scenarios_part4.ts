import type { ScenarioSpec } from "./scenarios";

export const SCENARIOS_PART4: ScenarioSpec[] = [
  {
    slug: "translate-medical-record",
    preset: "contract_finance",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: false,
    samples: [
      {
        id: "austria",
        srcImg: "/seo/translate-medical-record/austria_en_src.webp",
        dstImg: "/seo/translate-medical-record/austria_en_dst.webp",
        label: {
          en: "Clinical Blood Lab Panel with SI Units (DE → EN)",
          zh: "美国 LabCorp 临床免疫检验报告 + SI 单位保护（英 → 中）",
          ja: "血液検査レポート・SI単位保護（独 → 英）",
          de: "Klinischer Laborbefund mit SI-Einheiten (DE → EN)",
        },
        byLocale: {
          zh: {
            srcImg: "/seo/translate-medical-record/labcorp_cd4_zh_src.webp",
            dstImg: "/seo/translate-medical-record/labcorp_cd4_zh_dst.webp",
            langPair: "EN → ZH",
          },
        },
      },
      {
        id: "labcorp",
        srcImg: "/seo/translate-medical-record/labcorp_cd4_zh_src.webp",
        dstImg: "/seo/translate-medical-record/labcorp_cd4_zh_dst.webp",
        label: {
          en: "LabCorp Immunology Report (EN → ZH)",
          zh: "美国 LabCorp 临床免疫检验报告（英 → 中）",
          ja: "LabCorp 免疫検査報告書（英 → 中）",
          de: "LabCorp Immunologie-Laborbericht (EN → ZH)",
        },
      },
    ],
    copy: {
      en: {
        title: "Medical Record & Lab Report Translation",
        metaTitle: "Translate Medical Record & Lab Report PDF · Keep SI Units & Reference Ranges",
        metaDescription: "Translate clinical lab reports, discharge summaries, and diagnostic PDFs while locking SI units (mmol/L, mg/dL, U/L), numeric results, and reference ranges.",
        badge: "HEALTHCARE & LABS",
        headline: "Translate medical records & lab panels with exact results, units, and reference columns.",
        subheadline: "Protects clinical SI units, measured values, and abnormal flags from shifting columns or misfiring during translation.",
        painPoints: [
          "Exempts clinical SI units (mmol/L, mg/dL, U/L, x10E3/uL) and locks lab values & reference intervals.",
          "Preserves PDF word-spacing (`Tw`) so locked numeric result columns never drift onto biomarker labels.",
          "Auto-deletes workspaces after 24h with 1-click immediate physical shredding.",
        ],
        faqs: [
          { q: "Will lab values or SI units like mg/dL or mmol/L get altered?", a: "No. Numeric measurements, reference intervals, and clinical SI units are automatically protected." },
          { q: "How is patient privacy handled?", a: "Workspaces auto-expire after 24h and can be permanently shredded in one click from History." },
        ],
      },
      zh: {
        title: "医疗病历 / 化验单翻译",
        metaTitle: "医院化验单与病历报告 PDF 翻译 · 锁定检验数值、参考区间与 SI 单位",
        metaDescription: "专业海外就医病历、血液检验报告与体检 PDF 翻译。精准保护 mmol/L、mg/dL 等医学 SI 单位与参考范围列对齐，支持一键物理粉碎。",
        badge: "医疗 · 海外就医",
        headline: "病历与化验单高保真翻译，检验指标、参考区间与 SI 单位零错位。",
        subheadline: "专为跨国二诊与保险理赔设计：锁定实测数值与医学 SI 单位，补偿 PDF 词距防止数值左移压字，支持阅后一键粉碎。",
        painPoints: [
          "精准豁免 mmol/l、mg/dl、U/l、x10E3/uL 等临床 SI 单位，杜绝漏译报错。",
          "擦除原文时精确补偿 PDF 词距（Tw），锁死检验数值绝不左移压住指标名。",
          "支持 24 小时自动清理与历史面板一键物理粉碎，保护患者隐私。",
        ],
        faqs: [
          { q: "化验单上的实测值和参考区间会串行或改错吗？", a: "不会。系统自动锁定数值、区间与 SI 医学单位并严守原有列坐标。" },
          { q: "病历隐私文件怎么清理？", a: "在左侧「翻译历史」中点击删除即可立即物理销毁工作区文件。" },
        ],
      },
      ja: {
        title: "診断書・検査結果 PDF 翻訳",
        metaTitle: "診断書・血液検査レポート PDF 翻訳｜数値・基準範囲・SI単位を完全保持",
        metaDescription: "海外医療相談・保険申請向けの検査結果・カルテ PDF をレイアウト維持で翻訳。mmol/L・mg/dL 等の臨床単位と基準値列を保護。",
        badge: "医療・検査レポート",
        headline: "検査結果・診断書 PDF を測定値・基準範囲・SI単位そのまま正確に翻訳。",
        subheadline: "臨床 SI 単位と測定値・異常値フラグの列ズレを防止。翻訳後は履歴画面からワンクリックで物理削除できます。",
        painPoints: [
          "mmol/L・mg/dL・U/L 等の臨床 SI 単位と基準範囲を自動保護。",
          "PDF 単語間隔を厳密補正し、ロック済み数値列のズレを完全に防止。",
          "24時間自動消去とワンクリック即時物理削除でプライバシーを保護。",
        ],
        faqs: [
          { q: "検査数値や単位が崩れることはありませんか？", a: "ありません。測定値・基準範囲・SI 単位は自動保護され元の列に維持されます。" },
          { q: "個人情報を含むファイルはすぐ消せますか？", a: "左メニューの「翻訳履歴」からいつでも即時物理削除できます。" },
        ],
      },
      de: {
        title: "Arztbrief & Laborbefund übersetzen",
        metaTitle: "Arztbrief & Laborbefund PDF übersetzen · SI-Einheiten & Referenzwerte erhalten",
        metaDescription: "Übersetzen Sie Laborbefunde, Arztbriefe und Klinikberichte — Messwerte, Referenzbereiche und SI-Einheiten (mmol/L, mg/dL) bleiben exakt ausgerichtet.",
        badge: "MEDIZIN & LABOR",
        headline: "Arztbriefe & Laborbefunde übersetzen — Werte, Bereiche & Einheiten exakt.",
        subheadline: "Schützt klinische SI-Einheiten und Referenzspalten vor Verschiebung. Sofortiges physisches Löschen per Klick im Verlauf.",
        painPoints: [
          "Sperrt Laborwerte, Referenzintervalle und klinische SI-Einheiten (mmol/L, mg/dL, U/L).",
          "Kompensiert PDF-Wortabstände (Tw), damit Messwerte niemals in Textspalten rutschen.",
          "24h-Auto-Löschung plus Sofort-Schreddern im Verlauf für maximale Vertraulichkeit.",
        ],
        faqs: [
          { q: "Bleiben Laborwerte und SI-Einheiten unverändert?", a: "Ja. Alle Messwerte, Referenzbereiche und SI-Einheiten werden automatisch gesperrt." },
          { q: "Wie werden sensible Patientendaten gelöscht?", a: "Jeder Auftrag lässt sich im Verlauf sofort physisch entfernen oder verfällt nach 24h." },
        ],
      },
    },
  },
];
