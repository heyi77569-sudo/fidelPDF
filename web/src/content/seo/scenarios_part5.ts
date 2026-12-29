import type { ScenarioSpec } from "./scenarios";

export const SCENARIOS_PART5: ScenarioSpec[] = [
  {
    slug: "translate-research-paper",
    preset: "academic",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: false,
    samples: [
      {
        id: "ieee",
        srcImg: "/seo/translate-research-paper/ieee_zh_src.webp",
        dstImg: "/seo/translate-research-paper/ieee_es_dst.webp",
        label: {
          en: "IEEE Two-Column Paper with Formulas (EN → ES)",
          zh: "IEEE 双栏学术论文 + 行内公式保护（英 → 中）",
          ja: "IEEE 二段組論文・数式保護（英 → 日）",
          de: "IEEE-Zweispalter mit Formeln (EN → DE)",
        },
        byLocale: {
          en: { dstImg: "/seo/translate-research-paper/ieee_es_dst.webp", langPair: "EN → ES" },
          zh: { dstImg: "/seo/translate-research-paper/ieee_zh_dst.webp", langPair: "EN → ZH" },
          de: { dstImg: "/seo/translate-research-paper/ieee_de_dst.webp", langPair: "EN → DE" },
          ja: { dstImg: "/seo/translate-research-paper/ieee_ja_dst.webp", langPair: "EN → JA" },
        },
      },
      {
        id: "bitcoin",
        srcImg: "/seo/translate-research-paper/bitcoin_zh_src.webp",
        dstImg: "/seo/translate-research-paper/bitcoin_zh_dst.webp",
        label: {
          en: "Academic Whitepaper with Diagrams & Math (EN → ZH)",
          zh: "经典学术白皮书 + 图表与公式（英 → 中）",
          ja: "学術ホワイトペーパー・図表と数式保持（英 → 中）",
          de: "Wissenschaftliches Whitepaper mit Formeln (EN → ZH)",
        },
      },
    ],
    copy: {
      en: {
        title: "Academic Research Paper Translation",
        metaTitle: "Translate Research Paper PDF · Keep 2-Column Layout, Math & Citations",
        metaDescription: "Translate IEEE, arXiv, Elsevier, and Nature two-column PDFs while preserving LaTeX equations, superscripts, figures, and side-by-side bilingual reading.",
        badge: "ACADEMIC & ARXIV",
        headline: "Translate two-column research papers without breaking LaTeX formulas or citations.",
        subheadline: "Protects display & inline equations, superscripts, figure captions, and justified two-column alignment with instant bilingual export.",
        painPoints: [
          "Isolates inline math variables, equations, and superscript citation numbers via coordinate-exact protection.",
          "Stitches cross-column and cross-page split sentences smoothly before translating.",
          "Exports side-by-side bilingual PDFs ideal for deep academic reading.",
        ],
        faqs: [
          { q: "Will LaTeX formulas or variable symbols like α, β, g=1.06 break?", a: "No. Display equations are locked and inline math symbols are preserved using original vector glyphs." },
          { q: "Does it handle dense two-column IEEE and Elsevier PDFs?", a: "Yes. XY-Cut + PP-DocLayoutV3 keeps columns, footnotes, and citations cleanly separated." },
        ],
      },
      zh: {
        title: "学术论文 / arXiv PDF 翻译",
        metaTitle: "学术论文 PDF 双语翻译 · 保留双栏排版、LaTeX 公式、上标引用与图表",
        metaDescription: "专业 IEEE、arXiv、Elsevier 双栏论文翻译工具。精准保护数学公式、上标引用、行内斜体变量与跨栏长句，支持左右双语对照导出。",
        badge: "科研 · 双栏论文",
        headline: "IEEE / arXiv 双栏论文精翻，数学公式零错乱、引用上标零脱落。",
        subheadline: "坐标级保护行内数学符号与独立公式块，智能缝合跨栏/跨页断句与两端对齐碎片，一键导出左右双语对照精读版。",
        painPoints: [
          "精准识别并原样保留行内公式、上下标引用与独立方程块，杜绝公式乱码。",
          "跨栏与跨页断句自动合句翻译后再回填，译文流畅不割裂。",
          "支持单语覆盖与左右双语对照模式，配合术语表确保专业名词全篇统一。",
        ],
        faqs: [
          { q: "LaTeX 排版的数学公式和希腊字母会被翻坏吗？", a: "不会。Pass 4 采用坐标级打码与 XObject 原样保留，确保公式矢量清晰如初。" },
          { q: "双栏跨页断掉的长难句会分成两半硬翻吗？", a: "不会。引擎通过 flow_link 自动跨栏跨页合句翻译，语序更地道。" },
        ],
      },
      ja: {
        title: "学術論文・arXiv PDF 翻訳",
        metaTitle: "学術論文 PDF 翻訳｜二段組・LaTeX数式・引用上付き文字を完全維持",
        metaDescription: "IEEE・arXiv・Elsevier などの二段組論文を数式・図表・脚注そのまま翻訳。研究リーディングに最適な左右対訳 PDF 出力に対応。",
        badge: "学術論文・研究",
        headline: "二段組の学術論文を LaTeX 数式・引用上付き文字そのまま高精度翻訳。",
        subheadline: "数式・変数・上付き引用番号を座標レベルで保護し、段またぎの文を結合してから翻訳。左右対訳 PDF で快適に精読できます。",
        painPoints: [
          "インライン数式・独立数式・引用上付き番号を元のベクターのまま保護。",
          "段またぎ・ページまたぎの文を自動結合して自然な訳文を生成。",
          "論文精読に便利な左右対訳（dual_side）出力と専門用語集に対応。",
        ],
        faqs: [
          { q: "数式やギリシャ文字が崩れることはありませんか？", a: "ありません。数式ブロックとインライン記号はベクターのまま保護されます。" },
          { q: "二段組の左右の段が混ざることはありませんか？", a: "視覚レイアウト解析により二段組の読み順を正確に分離します。" },
        ],
      },
      de: {
        title: "Fachartikel & Studien übersetzen",
        metaTitle: "Wissenschaftliche Paper PDF übersetzen · 2-Spalten, Formeln & Zitate erhalten",
        metaDescription: "Übersetzen Sie IEEE-, arXiv- und Elsevier-Paper im 2-Spalten-Layout — LaTeX-Formeln, Hochzahlen und Abbildungen bleiben vollständig erhalten.",
        badge: "FORSCHUNG & ARXIV",
        headline: "Zweispaltige Fachartikel übersetzen — Formeln & Zitate bleiben unberührt.",
        subheadline: "Schützt Inline- und Display-Gleichungen sowie hochgestellte Zitate, verbindet spaltenübergreifende Sätze und exportiert zweisprachige PDFs.",
        painPoints: [
          "Koordinatengenaue Sicherung von Inline-Formeln, Gleichungen und Zitat-Hochzahlen.",
          "Verbindet getrennte Sätze über Spalten- und Seitengrenzen hinweg vor dem Übersetzen.",
          "Nebeneinander-Export (dual_side) für schnelles wissenschaftliches Lesen.",
        ],
        faqs: [
          { q: "Bleiben LaTeX-Formeln und Symbole intakt?", a: "Ja. Formeln werden als geschützte Vektorelemente unverändert übernommen." },
          { q: "Werden zweispaltige IEEE-Layouts sauber getrennt?", a: "Ja, durch kombinierte XY-Cut- und visuelle Layout-Erkennung." },
        ],
      },
    },
  },
];
