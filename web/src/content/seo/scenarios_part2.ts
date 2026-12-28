import type { ScenarioSpec } from "./scenarios";

export const SCENARIOS_PART2: ScenarioSpec[] = [
  {
    slug: "translate-diploma",
    preset: "contract_finance",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: false,
    samples: [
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
      {
        id: "syracuse",
        srcImg: "/seo/translate-diploma/syracuse_es_src.webp",
        dstImg: "/seo/translate-diploma/syracuse_es_dst.webp",
        label: {
          en: "Syracuse Parchment Transcript · Security Watermark (EN → ES)",
          zh: "美国雪城大学官方成绩单 · 防伪斜水印保护（英 → 西）",
          ja: "シラキュース大学公式成績証明書・透かし保護（英 → 西）",
          de: "Offizielles Parchment-Zeugnis mit Wasserzeichen (EN → ES)",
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
    ],
    copy: {
      en: {
        title: "Diploma & Transcript PDF Translation",
        metaTitle: "Translate Diploma & Academic Transcript PDF · Preserve Watermarks & GPA",
        metaDescription: "Translate official university transcripts, diplomas, and certificates while protecting GPA tables, Parchment security watermarks, and registrar seals.",
        badge: "EDUCATION & ADMISSIONS",
        headline: "Translate diplomas & transcripts with intact GPAs, seals, and security patterns.",
        subheadline: "Ignores semi-transparent anti-forgery watermarks, locks course credits & GPA figures, and preserves university seals.",
        painPoints: [
          "Filters Parchment/registrar low-alpha security watermarks so they never turn into giant black noise.",
          "Locks course codes, credit hours, GPAs, and graduation dates.",
          "Preserves institutional crests, borders, and red/blue registrar seals.",
        ],
        faqs: [
          { q: "Will anti-forgery background text ruin my transcript translation?", a: "No. FidelPDF skips low-opacity security watermarks and tiled white safety patterns automatically." },
          { q: "Are credits and GPA scores preserved accurately?", a: "Yes. Course codes and numerical grade columns stay locked and strictly aligned." },
        ],
      },
      zh: {
        title: "学历学位 / 成绩单翻译",
        metaTitle: "大学成绩单与学历学位证书 PDF 翻译 · 保护防伪水印、GPA 与红章",
        metaDescription: "专业留学成绩单、毕业证与学位证 PDF 翻译。精准忽略防伪暗纹水印，锁定课程学分与 GPA，完整保留学校印章与排版。",
        badge: "留学 · 学历认证",
        headline: "成绩单与学历证书高保真翻译，GPA 零错位、防伪底纹零污染。",
        subheadline: "智能过滤 Parchment 电子成绩单半透明防伪水印，自动锁定学分绩点与课程编号，完整保留校徽、边框与教务处公章。",
        painPoints: [
          "跳过半透明斜向防伪水印与全页平铺白色底纹，绝不翻译成满屏黑字乱码。",
          "自动锁定课程代码、学分、GPA 与毕业日期，保证审核数据零误差。",
          "完整保留学校徽章、证书花边与教务处红章。",
        ],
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
