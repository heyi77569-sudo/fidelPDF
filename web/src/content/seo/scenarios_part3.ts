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
          zh: "扫描法律合同 + 蓝墨水手写边签保护（西 → 中）",
          ja: "スキャン契約書・青インク手書き署名保護（西 → 日）",
          de: "Gescannter Gerichtsvertrag mit blauer Signatur (ES → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-legal-document/mexico_scjn_en_dst.webp", langPair: "ES → EN" },
          zh: { dstImg: "/seo/translate-legal-document/mexico_scjn_zh_dst.webp", langPair: "ES → ZH" },
          de: { dstImg: "/seo/translate-legal-document/mexico_scjn_de_dst.webp", langPair: "ES → DE" },
          ja: { dstImg: "/seo/translate-legal-document/mexico_scjn_ja_dst.webp", langPair: "ES → JA" },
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
        title: "Translate Legal Documents, Contracts & NDAs",
        metaTitle: "Translate Legal Documents PDF · Contracts, NDAs & Court Filings Layout Intact",
        metaDescription: "Translate legal documents, commercial contracts, NDAs, and scanned court filings in seconds instead of paying $24.95/page. Preserves clause numbering, red seals, signatures, and glossary terms.",
        badge: "LEGAL DOCUMENTS & CONTRACTS",
        headline: "Translate legal documents & contracts with intact clauses, signatures, and seals.",
        subheadline: "Skip $24.95/page manual delays for contract review, cross-border due diligence, and NDA negotiations. Locks handwritten signatures and stamps, keeps legal terms consistent, and exports side-by-side bilingual PDFs.",
        painPoints: [
          "Auto-locks handwritten signatures (including blue-ink margin initials) and composites red company/court seals back on top.",
          "Enforces document-wide legal glossary consistency across 50+ page contracts with automated Pass 6d reconciliation.",
          "Exports clean side-by-side bilingual PDFs (dual_side) for fast counsel review, with 24-hour automatic file shredding.",
        ],
        supportedDocsHeading: "Legal Documents & Contracts You Can Translate",
        supportedDocs: [
          "Commercial & Sales Contracts",
          "NDAs & Confidentiality Agreements",
          "Employment & Lease Agreements",
          "Loan & Financing Agreements",
          "Articles of Association & Bylaws",
          "Power of Attorney (POA)",
          "Court Judgments & Pleadings",
          "Affidavits & Witness Statements",
          "Terms of Service & Privacy Policies",
          "Cross-Border Tender & Bid Documents",
        ],
        faqs: [
          { q: "How do I translate legal documents with AI without breaking clause numbering or signatures?", a: "Upload your native or scanned legal PDF directly. FidelPDF preserves every numbered clause (1.1, 1.2(a)), auto-locks handwritten signatures and margin initials, and restores red stamps on top." },
          { q: "When should I use FidelPDF vs. a $24.95/page certified legal translation agency?", a: "Use FidelPDF for instant contract drafting, cross-border M&A/due diligence, NDA negotiations, counsel review, and internal filings at a fraction of the cost. If a court or immigration authority strictly mandates a signed human certification statement, use FidelPDF for immediate review and pair with a local notary/agency as required." },
          { q: "Can I export a bilingual side-by-side contract for lawyer review?", a: "Yes. Select Side-by-Side (dual_side) export mode in the workbench to place each original legal page next to its translated counterpart 1:1." },
          { q: "Are confidential legal contracts and NDAs kept private?", a: "Yes. Uploaded legal PDFs are isolated per job and permanently shredded within 24 hours — never used to train models." },
        ],
      },
      zh: {
        title: "法律合同与商业文件 PDF 翻译",
        metaTitle: "法律文件与商业合同 PDF 翻译 · 保留条款编号、手写签名、公章与双语对照",
        metaDescription: "专业跨境商业合同、NDA 保密协议、借款合同、公司章程与法院文书 PDF 翻译。锁定手写签名与红章骑缝章，全书术语一致，支持左右双语对照导出与 24 小时物理粉碎。",
        badge: "法务 · 商业合同",
        headline: "法律文件与商业合同高保真翻译，条款编号、手写签名与红章零损伤。",
        subheadline: "告别传统律所动辄数十元/页的漫长等待，秒级完成涉外合同审阅、尽调与协议谈判。自动保护蓝黑签字与红章骑缝章，一键导出左右双语对照版供法务核对。",
        painPoints: [
          "自动识别并锁定手写签名（含页边蓝墨水短签）与红色公章/骑缝章，不漏译不错位。",
          "全书术语收割 + 译后一致性巡检，确保甲方/乙方、违约条款与法律定义跨百页前后统一。",
          "一键导出左右对照双语 PDF 供律师逐条审校，任务文件 24 小时自动物理粉碎保障机密。",
        ],
        supportedDocsHeading: "常见实务法律文件与商业合同",
        supportedDocs: ["跨境买卖与采购合同", "NDA 保密协议", "经销/代理与服务协议", "借款与担保合同", "公司章程与股东协议", "授权委托书 (POA)", "租赁与劳动合同", "法院判决书与诉讼证据", "招投标法律条款"],
        faqs: [
          { q: "合同上的手写签字和骑缝章会被擦掉吗？", a: "不会。手写签名自动锁定原图，公章与骑缝章独立提取并在导出时回盖在译文顶层。" },
          { q: "支持双语左右对照版导出供律师审阅吗？", a: "支持。工作台右上角直接选择「左右对照 (dual_side)」一键导出逐页对齐的双语 PDF。" },
          { q: "机密商业合同与 NDA 上传后安全吗？", a: "安全。所有上传文件按独立任务隔离存储，默认 24 小时自动彻底销毁，绝不用于模型训练。" },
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
