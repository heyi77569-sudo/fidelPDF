import type { ScenarioSpec } from "./scenarios";

export const SCENARIOS_PART7: ScenarioSpec[] = [
  {
    slug: "translate-technical-manual",
    preset: "brochure_manual",
    defaultTargetLang: { en: "en", zh: "zh", ja: "ja", de: "de" },
    translateImagesDefault: true,
    samples: [
      {
        id: "sds_tech",
        srcImg: "/seo/translate-sds/sds_zh_src.webp",
        dstImg: "/seo/translate-sds/sds_zh_dst.webp",
        label: {
          en: "SGS Technical Compliance Manual · Embedded Footer Translated, Red Seal & QR Intact (EN → ZH)",
          zh: "SGS 工业技术说明书 · 底部免责图片同步译出、红章手签与二维码无损（英 → 中）",
          ja: "SGS 工業技術シート・フッター画像も翻訳、印影＆QR完全保護（英 → 中）",
          de: "SGS Technisches Datenblatt · Fußzeilen-Bild übersetzt, Siegel & QR intakt (EN → ZH)",
        },
      },
      {
        id: "apc",
        srcImg: "/seo/translate-technical-manual/apc_zh_src.webp",
        dstImg: "/seo/translate-technical-manual/apc_zh_dst.webp",
        label: {
          en: "Schneider APC Engineering CAD Drawing & Title Block (EN → ZH)",
          zh: "施耐德 APC 工程 CAD 图纸与技术注释表（英 → 中）",
          ja: "Schneider APC 産業 CAD 図面・仕様表（英 → 中）",
          de: "Schneider APC Technische CAD-Zeichnung (EN → ZH)",
        },
      },
      {
        id: "cwdz_spec",
        srcImg: "/seo/translate-technical-manual/cwdz_p2_src.webp",
        dstImg: "/seo/translate-technical-manual/cwdz_p2_dst.webp",
        label: {
          en: "Industrial Transmitter Technical Manual & Diagonal-Header Spec Tables (EN → ZH)",
          zh: "工业防爆变送器技术手册 · 斜线表头与防爆电气参数零错位（英 → 中）",
          ja: "産業用防爆トランスミッタ取扱説明書・斜線見出し仕様表（英 → 中）",
          de: "Industrie-Transmitter Handbuch · Diagonale Tabellenköpfe & Ex-Daten (EN → ZH)",
        },
      },
    ],
    copy: {
      en: {
        title: "Technical Manual & User Guide Translation",
        metaTitle: "Translate Technical Manual PDF · Keep Exploded Diagrams, Model IDs & Specs",
        metaDescription: "Translate product manuals, CAD drawings, and industrial user guides while protecting model numbers, measurements, callouts, and dense specification tables.",
        badge: "HARDWARE & ENGINEERING",
        headline: "Translate technical manuals & CAD guides without shifting callouts or model IDs.",
        subheadline: "Protects part numbers, dimensions, wiring labels, and spec matrices while supporting multi-language reuse from a single stripped base PDF.",
        painPoints: [
          "Automatically guards part numbers, voltages, tolerances, and units (mm, kW, V, Hz).",
          "Vision-first table authority prevents CAD/packaging outer frames from crushing diagrams.",
          "Reuse one cleaned base PDF to export into 19 languages in seconds.",
        ],
        faqs: [
          { q: "Will model codes like XR-900 or technical specs get translated by mistake?", a: "No. Pass 4 locks product model codes, measurements, and serial identifiers automatically." },
          { q: "Can I translate the same manual into German, Japanese, and Spanish without re-parsing?", a: "Yes. Reuse the stripped clean base directly inside the workbench for instant multi-language derivation." },
        ],
      },
      zh: {
        title: "技术手册 / 产品说明书翻译",
        metaTitle: "产品说明书与技术手册 PDF 翻译 · 保护型号参数、爆炸图标注与规格表",
        metaDescription: "专业工业设备说明书、CAD 图纸与出海产品手册翻译。自动保护型号与量纲单位，支持一次剥离底板极速派生 19 语种版本。",
        badge: "出海硬件 · 技术手册",
        headline: "技术手册与说明书高保真翻译，型号参数零误译、爆炸图标注零错位。",
        subheadline: "视觉定骨架隔离 CAD 刀线与表格，自动守护产品型号、电压功率与公差单位，一份底板快速复用派生多国语言说明书。",
        painPoints: [
          "自动保护产品型号、规格参数与工业量纲（mm、V、Hz、kW），绝不乱译。",
          "视觉模型优先区分真表格与 CAD/爆炸图外框，标注框清晰不压图。",
          "底板跨语种复用：一次解析剥离后，一键派生英/德/日/西/韩等多语说明书。",
        ],
        faqs: [
          { q: "说明书里的型号编码和电气参数会被误翻吗？", a: "不会。系统自动识别并打码保护型号编号、尺寸单位与安全认证标识。" },
          { q: "出海产品需要同时出德语、日语、西班牙语说明书能提速吗？", a: "支持底板复用：首语种解析完成后，切换其他语种跳过解析直奔翻译。" },
        ],
      },
      ja: {
        title: "取扱説明書・技術マニュアル翻訳",
        metaTitle: "取扱説明書・技術マニュアル PDF 翻訳｜型番・分解図・仕様表を完全保護",
        metaDescription: "製品マニュアル・CAD 図面・設置ガイドをレイアウト維持で多言語化。型番や単位を自動保護し、1つの下地から19言語へ高速展開。",
        badge: "製造・技術マニュアル",
        headline: "技術マニュアル・取扱説明書を型番・図解ラベル・仕様表そのまま多言語化。",
        subheadline: "CAD 枠線と仕様表を正確に分離し、型番・電圧・寸法単位を自動保護。1度解析した下地を再利用して複数言語版を高速生成できます。",
        painPoints: [
          "型番・部品番号・電圧・公差・単位（mm・V・Hz・kW）を自動保護。",
          "視覚モデルで CAD 外枠と仕様表を分離し、分解図の引出線ラベルも崩さない。",
          "下地 PDF を再利用して英・独・中・韓など多言語マニュアルを高速生成。",
        ],
        faqs: [
          { q: "製品型番や電気仕様の単位が誤訳されることはありますか？", a: "ありません。型番・寸法・電気単位は自動ロックされ原文のまま保持されます。" },
          { q: "同じマニュアルを複数言語へ効率よく展開できますか？", a: "はい、解析済み下地を再利用して他の言語へ即座に切り替え翻訳できます。" },
        ],
      },
      de: {
        title: "Technische Handbücher übersetzen",
        metaTitle: "Technisches Handbuch & Anleitung PDF übersetzen · Modellnummern & Pläne erhalten",
        metaDescription: "Übersetzen Sie Bedienungsanleitungen, CAD-Zeichnungen und Spezifikationen — Modellcodes, Maßeinheiten und Explosionszeichnungen bleiben exakt.",
        badge: "TECHNIK & HANDBUCH",
        headline: "Technische Handbücher & CAD-Anleitungen übersetzen — Maße & Codes exakt.",
        subheadline: "Schützt Teilenummern, elektrische Werte und Explosions-Callouts. Einmal gereinigte Basis für bis zu 19 Zielsprachen wiederverwendbar.",
        painPoints: [
          "Sperrt Modellnummern, Spannungen, Toleranzen und Einheiten (mm, kW, V, Hz).",
          "Trennt CAD-Rahmen sauber von Spezifikationstabellen ohne Layout-Kollision.",
          "Wiederverwendung derselben Basis-PDF für blitzschnelle Mehrsprachen-Exporte.",
        ],
        faqs: [
          { q: "Werden Modellcodes oder technische Einheiten übersetzt?", a: "Nein. Modellnummern, Messwerte und Zertifizierungszeichen bleiben automatisch gesperrt." },
          { q: "Kann ich dasselbe Handbuch schnell in mehrere Sprachen ableiten?", a: "Ja — über „Basis wiederverwenden“ sparen Sie die komplette Layout-Analyse." },
        ],
      },
    },
  },
];
