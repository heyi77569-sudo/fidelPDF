import type { ScenarioSpec } from "./scenarios";

export const SCENARIOS_PART3: ScenarioSpec[] = [
  {
    slug: "translate-legal-document",
    preset: "contract_finance",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: false,
    samples: [
      {
        id: "mexico",
        srcImg: "/seo/translate-legal-document/mexico_scjn_en_src.webp",
        dstImg: "/seo/translate-legal-document/mexico_scjn_en_dst.webp",
        label: {
          en: "Scanned Court Contract with Blue Ink Margin Signature (ES → EN)",
          zh: "扫描法律合同 + 蓝墨水手写边签保护（西 → 英）",
          ja: "スキャン契約書・青インク手書き署名保護（西 → 英）",
          de: "Gescannter Gerichtsvertrag mit blauer Signatur (ES → EN)",
        },
      },
      {
        id: "psbc",
        srcImg: "/seo/translate-legal-document/psbc_loan_en_src.webp",
        dstImg: "/seo/translate-legal-document/psbc_loan_en_dst.webp",
        label: {
          en: "Loan Agreement with Red Seal & Clauses (ZH → EN)",
          zh: "银行借款合同 + 条款编号与红章保留（中 → 英）",
          ja: "銀行融資契約書・条項番号と朱肉印影保持（中 → 英）",
          de: "Darlehensvertrag mit Klauseln & rotem Siegel (ZH → EN)",
        },
      },
    ],
    copy: {
      en: {
        title: "Legal Contract & Agreement Translation",
        metaTitle: "Translate Legal Contract PDF · Preserve Clauses, Signatures & Seals",
        metaDescription: "Translate legal agreements, scanned contracts, and court filings while preserving clause numbering, red seals, handwritten signatures, and consistent terminology.",
        badge: "LEGAL & COMPLIANCE",
        headline: "Translate contracts & legal PDFs with intact signatures, seals, and clause hierarchy.",
        subheadline: "Locks handwritten signatures and company stamps, maintains consistent legal definitions across pages, and exports side-by-side bilingual review PDFs.",
        painPoints: [
          "Auto-locks handwritten signatures (including blue-ink margin initials) and red seals.",
          "Enforces document-wide legal glossary consistency with automated Pass 6d reconciliation.",
          "Exports clean side-by-side bilingual PDFs (dual_side) for fast counsel review.",
        ],
        faqs: [
          { q: "Will handwritten signatures or company stamps be overwritten?", a: "No. Signatures are auto-locked and red seals / seam seals are composited back on top of translated text." },
          { q: "Can I export a bilingual side-by-side contract for lawyer review?", a: "Yes. Select Side-by-Side (dual_side) export mode in the workbench for 1:1 parallel pages." },
        ],
      },
      zh: {
        title: "法律合同 / 协议 PDF 翻译",
        metaTitle: "法律合同与协议 PDF 高保真翻译 · 保留条款编号、手写签名与公章",
        metaDescription: "专业涉外合同、借款协议与法院文书 PDF 翻译。锁定手写签名与红章骑缝章，全书术语自动一致，支持左右对照双语导出。",
        badge: "法务 · 跨境合同",
        headline: "合同协议高保真翻译，手写签名与红章零损坏、全书术语强一致。",
        subheadline: "自动保护蓝黑手写签字与红章/骑缝章，全书条款编号与跨页上下文语义连贯，一键导出左右双语对照版供律师审阅。",
        painPoints: [
          "自动识别并锁定手写签名（含页边蓝墨水短签）与红色公章/骑缝章。",
          "全书术语收割 + 译后一致性巡检，确保甲方/乙方与法律定义前后统一。",
          "支持一键导出左右对照双语 PDF，逐条核对效率翻倍。",
        ],
        faqs: [
          { q: "合同上的手写签字和骑缝章会被擦掉吗？", a: "不会。手写签名自动锁定原图，公章与骑缝章独立提取并在导出时回盖在译文顶层。" },
          { q: "支持双语左右对照版导出吗？", a: "支持。工作台右上角直接选择「左右对照 (dual_side)」一键导出。" },
        ],
      },
      ja: {
        title: "契約書・法務文書 PDF 翻訳",
        metaTitle: "契約書・法務文書 PDF 翻訳｜署名・公印・割印・条項番号を完全保護",
        metaDescription: "英文契約書・スキャン合意書をレイアウトそのまま翻訳。手書き署名と公印を自動保護し、左右対訳 PDF 出力にも対応。",
        badge: "法務・契約書",
        headline: "契約書・法的文書を署名・印影・条項階層そのまま高精度翻訳。",
        subheadline: "手書き署名や朱肉印影・割印を保護し、文書全体の法務用語を統一。リーガルチェックに最適な左右対訳 PDF もワンクリックで出力。",
        painPoints: [
          "手書き署名や青インクの欄外サイン、公印・割印を自動保護。",
          "文書全体の用語抽出と一貫性チェックで契約定義のブレを防止。",
          "法務レビューに便利な左右対訳（dual_side）PDF 書き出しに対応。",
        ],
        faqs: [
          { q: "契約書の手書きサインや割印が消えることはありますか？", a: "ありません。署名は自動ロック、印影は最前面レイヤーにそのまま復元されます。" },
          { q: "左右対訳形式で書き出せますか？", a: "はい、ワークベンチから1クリックで左右対訳 PDF を生成できます。" },
        ],
      },
      de: {
        title: "Verträge & Rechtsdokumente übersetzen",
        metaTitle: "Vertrag & Rechtsdokument PDF übersetzen · Unterschriften & Siegel schützen",
        metaDescription: "Übersetzen Sie Verträge, Urkunden und gescannte Vereinbarungen mit Schutz für Unterschriften, Stempel, Paragraphen und konsistenter Terminologie.",
        badge: "RECHT & COMPLIANCE",
        headline: "Verträge & Rechts-PDFs übersetzen — Klauseln, Signaturen & Siegel intakt.",
        subheadline: "Schützt handschriftliche Unterschriften und rote Stempel, hält Rechtsbegriffe dokumentweit konsistent und exportiert zweisprachige Review-PDFs.",
        painPoints: [
          "Sperrt handschriftliche Signaturen (auch blaue Randkürzel) und rote Siegel automatisch.",
          "Dokumentweiter Glossar-Abgleich garantiert konsistente Vertragsdefinitionen.",
          "Zweisprachiger Nebeneinander-Export (dual_side) für schnelle juristische Prüfung.",
        ],
        faqs: [
          { q: "Werden Unterschriften oder Firmenstempel überschrieben?", a: "Nein. Unterschriften bleiben gesperrt und rote Stempel liegen geschützt über dem Text." },
          { q: "Gibt es einen zweisprachigen Vergleichs-Export?", a: "Ja — wählen Sie einfach „Nebeneinander (dual_side)“ beim Export." },
        ],
      },
    },
  },
];
