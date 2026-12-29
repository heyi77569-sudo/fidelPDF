import type { ScenarioSpec } from "./scenarios";

export const SCENARIOS_PART2: ScenarioSpec[] = [
  {
    slug: "translate-diploma",
    preset: "contract_finance",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: false,
    samples: [
      {
        id: "syracuse",
        srcImg: "/seo/translate-diploma/syracuse_es_src.webp",
        dstImg: "/seo/translate-diploma/syracuse_es_dst.webp",
        label: {
          en: "Syracuse Parchment Official Transcript · Security Seal & Watermark (EN → ES)",
          zh: "美国雪城大学官方成绩单 · 蓝灰防伪水印与校徽保护（英 → 中）",
          ja: "シラキュース大学公式成績証明書・透かし＆公印保護（英 → 日）",
          de: "Offizielles Parchment-Zeugnis mit Wasserzeichen (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-diploma/syracuse_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-diploma/syracuse_zh_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-diploma/syracuse_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-diploma/syracuse_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "shandong",
        srcImg: "/seo/translate-diploma/shandong_en_src.webp",
        dstImg: "/seo/translate-diploma/shandong_en_dst.webp",
        label: {
          en: "University Academic Transcript · Dense Grade Table (ZH → EN)",
          zh: "国内高校中英文成绩单 · 窄列高密课表（中 → 英）",
          ja: "大学成績証明書・高密度単位表（中 → 英）",
          de: "Hochschul-Notenspiegel mit schmalen Spalten (ZH → EN)",
        },
      },
      {
        id: "derby",
        srcImg: "/seo/translate-diploma/derby_fr_src.webp",
        dstImg: "/seo/translate-diploma/derby_fr_dst.webp",
        label: {
          en: "UK University Honours Degree · Crest & Gold Seal (EN → FR)",
          zh: "英国大学荣誉学位证书 · 校徽与压印金章（英 → 法）",
          ja: "英国大学学位記・紋章＆エンボス印章（英 → 仏）",
          de: "Britische Abschlussurkunde · Wappen & Siegel (EN → FR)",
        },
      },
    ],
    copy: {
      en: {
        title: "Diploma & Academic Transcript Translation",
        metaTitle: "AI Diploma & Transcript Translation PDF · Preserve Crests, GPA Tables & Seals",
        metaDescription: "Instant AI diploma translation and academic transcript translation for university applications, HR verification, and credential review. Preserves GPA tables, crests, watermarks, and registrar seals.",
        badge: "DIPLOMA & TRANSCRIPT",
        headline: "Translate diplomas & academic transcripts with intact crests, GPAs, and seals.",
        subheadline: "Ideal for university admissions, overseas job applications, and credential evaluation previews. Ignores anti-forgery security watermarks, locks GPA & credit columns, and keeps university seals untouched.",
        painPoints: [
          "Filters Parchment/registrar low-alpha security watermarks so they never turn into giant black noise.",
          "Locks course codes, credit hours, GPAs, and graduation dates strictly in place.",
          "Preserves university coats of arms, embossed gold seals, borders, and dual handwritten signatures.",
        ],
        supportedDocsHeading: "Academic Diplomas & Credentials You Can Translate",
        supportedDocs: [
          "University & College Diplomas",
          "Bachelor's, Master's & PhD Degree Certificates",
          "Official Academic Transcripts",
          "High School Diplomas & Report Cards",
          "Parchment Electronic Transcripts",
          "Course Syllabi & Credit Evaluations",
          "Graduation & Enrollment Certificates",
          "Vocational & Professional Certificates",
        ],
        faqs: [
          { q: "Will anti-forgery background watermarks ruin my transcript translation?", a: "No. FidelPDF automatically skips low-opacity Parchment security watermarks and tiled white safety patterns while translating only the real academic content." },
          { q: "Are credits, course codes, and GPA scores preserved accurately?", a: "Yes. Course identifiers, credit hours, and GPA columns stay locked and precisely aligned with zero row shifts." },
          { q: "Can I use AI diploma translation for admissions or job applications?", a: "Yes — FidelPDF produces instant layout-identical translations for university pre-screening, HR verification, and personal archives. If a government agency or credential evaluator requires a signed human certification letter, you can use FidelPDF's clean output as a fast reference alongside certified review." },
        ],
      },
      zh: {
        title: "学历学位证书与成绩单 PDF 翻译",
        metaTitle: "毕业证、学位证与大学成绩单 PDF 翻译 · 保护校徽、防伪水印、GPA 与红章",
        metaDescription: "专业留学申请与海外求职成绩单、毕业证、学位证 PDF 翻译。精准过滤 Parchment 防伪暗纹水印，锁定课程学分与 GPA，完整保留校徽、压印金章与双签名。",
        badge: "留学 · 学历证书与成绩单",
        headline: "毕业证、学位证与成绩单高保真翻译，GPA 零错位、校徽印章零损伤。",
        subheadline: "智能过滤 Parchment 电子成绩单半透明防伪水印，自动锁定学分绩点与课程编号，完整保留大学校徽、证书花边、压印金章与双签字。",
        painPoints: [
          "跳过半透明斜向防伪水印与全页平铺白色底纹，绝不翻译成满屏黑字乱码。",
          "自动锁定课程代码、学分、GPA 与毕业日期，保证留学/HR 审核数据零误差。",
          "完整保留学校徽章、压印金章、证书边框与手写签名，支持活画布精修课程译名。",
        ],
        supportedDocsHeading: "支持的学历证书与成绩文件",
        supportedDocs: ["本科/硕士/博士学位证书", "大学毕业证书", "高校官方中英文成绩单", "美国 Parchment 电子成绩单", "高中毕业证与会考成绩单", "在读证明与预毕业证明", "课程大纲与学分证明", "职业资格与培训证书"],
        faqs: [
          { q: "美国大学电子成绩单带满屏斜水印能正常翻译吗？", a: "可以。引擎自动过滤低透明度防伪暗纹，只提取清晰的课程与成绩正文。" },
          { q: "课程名称译名不合心意能微调吗？", a: "支持在活画布直接点击修改任意课程名，或批量导入学校官方课程术语表。" },
        ],
      },
      ja: {
        title: "卒業証明書・成績証明書 PDF 翻訳",
        metaTitle: "卒業証明書・成績証明書 PDF 翻訳｜GPA・透かし・大学印を完全保護",
        metaDescription: "留学や海外就職に必要な大学成績証明書・卒業証明書 PDF をレイアウト維持で翻訳。透かし文字や GPA・単位数・公印を正確に保護。",
        badge: "留学・学歴認証",
        headline: "成績証明書・卒業証書を GPA・単位表・公印そのまま高精度翻訳。",
        subheadline: "半透明の偽造防止透かしを自動除外し、科目コード・単位数・GPA をロック。大学エンブレムと公印もそのまま保ちます。",
        painPoints: [
          "電子成績証明書の偽造防止透かしを誤訳せず綺麗にスキップ。",
          "科目コード・単位・GPA・日付をロックして正確性を担保。",
          "大学の紋章・装飾枠・公印を崩さず保持。",
        ],
        faqs: [
          { q: "透かしが入った電子成績証明書でも綺麗に訳せますか？", a: "はい。低不透明度のセキュリティ透かしを自動フィルタリングします。" },
          { q: "科目名を後から微調整できますか？", a: "ライブキャンバス上でクリック一つで直接修正・書き出し可能です。" },
        ],
      },
      de: {
        title: "Zeugnis & Diplom PDF übersetzen",
        metaTitle: "Zeugnis, Diplom & Transcript PDF übersetzen · Noten & Siegel erhalten",
        metaDescription: "Übersetzen Sie Hochschulzeugnisse, Diplome und Transcripts für Bewerbungen — mit Schutz für Notentabellen, Sicherheitswasserzeichen und Siegel.",
        badge: "BILDUNG & STUDIUM",
        headline: "Diplome & Notenspiegel übersetzen — Siegel, Noten & Wasserzeichen intakt.",
        subheadline: "Filtert halbtransparente Sicherheitswasserzeichen, sperrt ECTS/GPA-Werte und bewahrt Universitätsstempel originalgetreu.",
        painPoints: [
          "Ignoriert halbtransparente Sicherheitsmuster statt sie als schwarzen Text zu rendern.",
          "Sperrt Kursnummern, ECTS-Punkte, Noten und Abschlussdaten.",
          "Erhält Wappen, Rahmen und rote/blaue Behördensiegel.",
        ],
        faqs: [
          { q: "Stören Sicherheitswasserzeichen die Übersetzung?", a: "Nein. Niedrig-opake Sicherheitsmuster werden automatisch übersprungen." },
          { q: "Kann ich Fachbezeichnungen manuell anpassen?", a: "Ja — direkt im Live-Canvas oder über das integrierte Glossar." },
        ],
      },
    },
  },
];
