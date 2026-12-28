/* FidelPDF Workbench Core UX: 8-Step Pipeline Stepper, Guided Review Queue & 4-Lang i18n */
(function () {
  "use strict";

  const STEP_KEYS = [
    "parse_layout",
    "ocr_images",
    "pre_analyze",
    "parse_rest",
    "ocr_rest",
    "ai_translate",
    "redraw_images",
    "build_pdf",
  ];

  const I18N = {
    zh: {
      steps: {
        parse_layout: "解析版式",
        ocr_images: "识别图片文字",
        pre_analyze: "翻译前分析",
        parse_rest: "识别剩余页面",
        ocr_rest: "识别剩余图片",
        ai_translate: "AI 翻译",
        redraw_images: "重绘图片与底板",
        build_pdf: "生成保版式 PDF",
      },
      overlay_title: "正在高精度解析与翻译",
      overlay_sub_fast: "长文档已启用首屏快启，前 3 页完成后立即呈现",
      overlay_sub_std: "识别版式结构、抽取术语并保留原图与印章",
      stage_fast_ready: "前 3 页已就绪 · 后台处理剩余页面",
      stage_steps_btn: "进度详情",
      popover_title: "实时处理步骤",
      page_unit: "页",
      review_left: "处建议微调",
      review_done_all: "全部建议项已核对完毕 ✓",
      review_mark: "已阅",
      review_list: "清单",
      review_empty: "排版与译文全部达标，暂无待微调块",
      filter_all: "全部",
      filter_warn: "溢出/异常",
      filter_shrink: "大幅缩字",
      filter_comp: "AI 精简",
      tag_overflow: "溢出",
      tag_fallback: "回退原文",
      tag_term: "术语未命中",
      tag_shrink: "缩至 {pct}%",
      tag_compressed: "AI 已精简",
      btn_start: "解析并翻译",
      btn_switch: "复用底板译此语种",
      btn_history: "历史任务",
      btn_glossary: "术语表",
      btn_export: "固化导出",
      btn_warn_prefix: "待检: ",
      pane_left: "原稿视图",
      pane_right: "译文活画布",
      retranslate_page: "重译此页",
      page_n: "第 {n} 页",
      choose_pdf: "选择 PDF…",
    },
    en: {
      steps: {
        parse_layout: "Parse Layout",
        ocr_images: "Recognize Image Text",
        pre_analyze: "Pre-Translation Analysis",
        parse_rest: "Parse Remaining Pages",
        ocr_rest: "OCR Remaining Images",
        ai_translate: "AI Translation",
        redraw_images: "Redraw Base & Images",
        build_pdf: "Build Layout-Preserving PDF",
      },
      overlay_title: "Parsing & Translating PDF",
      overlay_sub_fast: "Fast-Start active: first 3 pages will appear immediately",
      overlay_sub_std: "Extracting layout geometry, glossary & preserving seals",
      stage_fast_ready: "First 3 pages ready · Processing remaining pages",
      stage_steps_btn: "Steps",
      popover_title: "Live Pipeline Progress",
      page_unit: "p",
      review_left: "items to review",
      review_done_all: "All review items checked ✓",
      review_mark: "Done",
      review_list: "List",
      review_empty: "No layout or translation warnings found",
      filter_all: "All",
      filter_warn: "Warnings",
      filter_shrink: "Shrunk",
      filter_comp: "Shortened",
      tag_overflow: "Overflow",
      tag_fallback: "Fallback",
      tag_term: "Term Miss",
      tag_shrink: "Scale {pct}%",
      tag_compressed: "Shortened",
      btn_start: "Parse & Translate",
      btn_switch: "Reuse Base & Translate",
      btn_history: "History",
      btn_glossary: "Glossary",
      btn_export: "Export PDF",
      btn_warn_prefix: "Review: ",
      pane_left: "Original PDF",
      pane_right: "Live Canvas",
      retranslate_page: "Retranslate Page",
      page_n: "Page {n}",
      choose_pdf: "Choose PDF…",
    },
    ja: {
      steps: {
        parse_layout: "レイアウト解析",
        ocr_images: "画像内テキスト認識",
        pre_analyze: "翻訳前分析・用語抽出",
        parse_rest: "残りのページを解析",
        ocr_rest: "残りの画像を認識",
        ai_translate: "AI 翻訳",
        redraw_images: "画像・下地の再描画",
        build_pdf: "レイアウト保持 PDF 生成",
      },
      overlay_title: "高精度レイアウト解析・翻訳中",
      overlay_sub_fast: "先頭3ページを優先表示し、残りをバックグラウンド処理します",
      overlay_sub_std: "段組み・表・図版・印影を保持したまま翻訳します",
      stage_fast_ready: "先頭3ページ表示済 · 残りのページを処理中",
      stage_steps_btn: "進捗詳細",
      popover_title: "処理ステップ",
      page_unit: "頁",
      review_left: "件の確認候補",
      review_done_all: "すべての確認候補をチェックしました ✓",
      review_mark: "確認済",
      review_list: "一覧",
      review_empty: "修正が必要な警告ブロックはありません",
      filter_all: "すべて",
      filter_warn: "溢れ/警告",
      filter_shrink: "縮小文字",
      filter_comp: "AI 短縮",
      tag_overflow: "枠溢れ",
      tag_fallback: "原文維持",
      tag_term: "用語不一致",
      tag_shrink: "縮小 {pct}%",
      tag_compressed: "AI 短縮済",
      btn_start: "解析して翻訳",
      btn_switch: "下地を再利用して翻訳",
      btn_history: "履歴",
      btn_glossary: "用語集",
      btn_export: "PDF 書き出し",
      btn_warn_prefix: "要確認: ",
      pane_left: "原本ビュー",
      pane_right: "翻訳ライブキャンバス",
      retranslate_page: "この頁を再翻訳",
      page_n: "{n} ページ",
      choose_pdf: "PDF を選択…",
    },
    de: {
      steps: {
        parse_layout: "Layout analysieren",
        ocr_images: "Bildtext erkennen (OCR)",
        pre_analyze: "Voranalyse & Glossar",
        parse_rest: "Restliche Seiten analysieren",
        ocr_rest: "Restliche Bilder erkennen",
        ai_translate: "KI-Übersetzung",
        redraw_images: "Basis & Bilder neu zeichnen",
        build_pdf: "Layout-PDF erzeugen",
      },
      overlay_title: "PDF wird präzise übersetzt",
      overlay_sub_fast: "Schnellstart aktiv: Die ersten 3 Seiten erscheinen sofort",
      overlay_sub_std: "Layout, Tabellen, Siegel und Schriftarten bleiben erhalten",
      stage_fast_ready: "Erste 3 Seiten bereit · Rest läuft im Hintergrund",
      stage_steps_btn: "Schritte",
      popover_title: "Live-Fortschritt",
      page_unit: "S.",
      review_left: "Punkte prüfen",
      review_done_all: "Alle Prüfpunkte erledigt ✓",
      review_mark: "Geprüft",
      review_list: "Liste",
      review_empty: "Keine Layout- oder Übersetzungswarnungen",
      filter_all: "Alle",
      filter_warn: "Warnungen",
      filter_shrink: "Verkleinert",
      filter_comp: "Gekürzt",
      tag_overflow: "Überlauf",
      tag_fallback: "Fallback",
      tag_term: "Begriff fehlt",
      tag_shrink: "Größe {pct}%",
      tag_compressed: "KI gekürzt",
      btn_start: "Analysieren & Übersetzen",
      btn_switch: "Basis wiederverwenden",
      btn_history: "Verlauf",
      btn_glossary: "Glossar",
      btn_export: "PDF exportieren",
      btn_warn_prefix: "Prüfen: ",
      pane_left: "Original-PDF",
      pane_right: "Übersetzungs-Canvas",
      retranslate_page: "Seite neu übersetzen",
      page_n: "Seite {n}",
      choose_pdf: "PDF wählen…",
    },
  };

  let uiLang = "zh";
  let pipelineFastStart = false;
  let pipelinePageCount = 1;
  let pipelineFirstReady = false;
  let stepStates = {};
  let reviewFilter = "all";
  let reviewCursor = 0;
  let reviewDismissed = false;
  const reviewedKeys = new Set();

  function el(id) { return document.getElementById(id); }
  function host() { return window.FidelCanvasHost || {}; }
  function dict() { return I18N[uiLang] || I18N.zh; }

  function t(key, vars) {
    let raw = dict()[key];
    if (raw === undefined) raw = (I18N.zh && I18N.zh[key]) || key;
    if (vars) {
      for (const [k, v] of Object.entries(vars)) raw = String(raw).replaceAll(`{${k}}`, String(v));
    }
    return raw;
  }

  function stepLabel(stepKey) {
    return (dict().steps && dict().steps[stepKey]) || (I18N.zh.steps[stepKey]) || stepKey;
  }

  function detectInitialUiLang() {
    try {
      const p = new URLSearchParams(window.location.search).get("ui_lang");
      if (p && I18N[p]) return p;
      const saved = localStorage.getItem("fidelpdf_ui_lang");
      if (saved && I18N[saved]) return saved;
      const nav = (navigator.language || "").toLowerCase();
      if (nav.startsWith("ja")) return "ja";
      if (nav.startsWith("de")) return "de";
      if (nav.startsWith("zh")) return "zh";
      if (nav.startsWith("en")) return "en";
    } catch (_) {}
    return "zh";
  }

  function setUiLang(nextLang, persist) {
    uiLang = I18N[nextLang] ? nextLang : "zh";
    if (persist !== false) {
      try { localStorage.setItem("fidelpdf_ui_lang", uiLang); } catch (_) {}
    }
    const sel = el("uiLangSelect");
    if (sel && sel.value !== uiLang) sel.value = uiLang;
    const setTxt = (id, text) => { const n = el(id); if (n) n.textContent = text; };
    setTxt("btnStart", t("btn_start"));
    setTxt("btnSwitchLang", t("btn_switch"));
    setTxt("btnHistory", t("btn_history"));
    setTxt("btnGlossary", t("btn_glossary"));
    setTxt("btnExport", t("btn_export"));
    setTxt("btnStageSteps", t("stage_steps_btn"));
    setTxt("spTitle", t("popover_title"));
    const fn = el("fileName");
    if (fn && (!el("pdfFile") || !el("pdfFile").files || !el("pdfFile").files.length)) {
      fn.textContent = t("choose_pdf");
    }
    const lh = document.querySelector("#leftPane .pane-head");
    if (lh && lh.childNodes.length >= 2) lh.childNodes[lh.childNodes.length - 1].textContent = t("pane_left");
    const rh = document.querySelector("#rightPane .pane-head");
    if (rh && rh.childNodes.length >= 2) rh.childNodes[rh.childNodes.length - 1].textContent = t("pane_right");
    renderAllSteppers();
    refreshReviewUI();
  }

  function applyUrlPresets() {
    try {
      const qs = new URLSearchParams(window.location.search);
      const dst = qs.get("dst_lang");
      if (dst && el("dstLang") && [...el("dstLang").options].some((o) => o.value === dst)) {
        el("dstLang").value = dst;
      }
      const pre = qs.get("preset");
      if (pre && el("preset") && [...el("preset").options].some((o) => o.value === pre)) {
        el("preset").value = pre;
      }
      const pgs = qs.get("pages");
      if (pgs && el("pagesSpec")) el("pagesSpec").value = pgs;
      const ti = qs.get("translate_images");
      if (ti !== null && el("chkTranslateImages")) {
        el("chkTranslateImages").checked = (ti === "1" || ti === "true");
      }
      const em = qs.get("export_mode");
      if (em && el("exportMode") && [...el("exportMode").options].some((o) => o.value === em)) {
        el("exportMode").value = em;
      }
    } catch (_) {}
  }

  /* ---------------- 8-Step Vertical Stepper ---------------- */
  function resetStepStates(fastStart, pageCount) {
    pipelineFastStart = !!fastStart;
    pipelinePageCount = Math.max(1, Number(pageCount || 1));
    pipelineFirstReady = false;
    stepStates = {};
    for (const k of STEP_KEYS) {
      const skipRest = !pipelineFastStart && (k === "parse_rest" || k === "ocr_rest");
      stepStates[k] = { status: skipRest ? "skipped" : "pending", meta: "" };
    }
  }

  function renderStepperInto(container) {
    if (!container) return;
    container.innerHTML = "";
    const visible = STEP_KEYS.filter((k) => (stepStates[k]?.status || "pending") !== "skipped");
    visible.forEach((k, idx) => {
      const st = stepStates[k] || { status: "pending", meta: "" };
      const row = document.createElement("div");
      row.className = `fp-step ${st.status}${idx === visible.length - 1 ? " is-last-visible" : ""}`;
      row.dataset.step = k;
      const ic = document.createElement("span");
      ic.className = "fp-step-ic";
      const lb = document.createElement("span");
      lb.className = "fp-step-label";
      lb.textContent = stepLabel(k);
      const mt = document.createElement("span");
      mt.className = "fp-step-meta";
      mt.textContent = st.meta || "";
      row.appendChild(ic);
      row.appendChild(lb);
      row.appendChild(mt);
      container.appendChild(row);
    });
  }

  function renderAllSteppers() {
    renderStepperInto(el("rlSteps"));
    renderStepperInto(el("stepperPopoverList"));
  }

  function startPipeline(fastStart, pageCount, reusedBase) {
    reviewDismissed = false;
    hideReviewBar();
    resetStepStates(fastStart, pageCount);
    if (reusedBase) {
      for (const k of ["parse_layout", "ocr_images", "parse_rest", "ocr_rest", "redraw_images"]) {
        stepStates[k] = { status: "skipped", meta: "" };
      }
      stepStates.pre_analyze = { status: "active", meta: "" };
    } else {
      stepStates.parse_layout = { status: "active", meta: "" };
    }
    const tEl = el("rlTitle"), sEl = el("rlSub");
    if (tEl) tEl.textContent = t("overlay_title");
    if (sEl) sEl.textContent = fastStart ? t("overlay_sub_fast") : t("overlay_sub_std");
    renderAllSteppers();
    const ov = el("rightLoadingOverlay");
    if (ov) ov.classList.add("active");
    closeStepperPopover();
  }

  function mapLegacyStage(data) {
    if (data.step && STEP_KEYS.includes(data.step)) {
      return { step: data.step, status: data.status || "active", done: data.done, total: data.total };
    }
    const st = data.stage;
    if (st === "prescan_glossary") return { step: "pre_analyze", status: "active" };
    if (st === "translating_pages") return { step: "ai_translate", status: "active" };
    if (st === "pass5_clean_base") return { step: "redraw_images", status: "active" };
    if (st === "pass1_to_4_parse" || st === "pass0_gatekeeper") return { step: "parse_layout", status: "active" };
    if (st === "pass7_typeset" || st === "pass8_9_write") return { step: "build_pdf", status: "active" };
    return null;
  }

  function onStageEvent(data) {
    if (!data) return;
    if (typeof data.fast_start === "boolean" && data.fast_start !== pipelineFastStart) {
      pipelineFastStart = data.fast_start;
      if (pipelineFastStart) {
        if (stepStates.parse_rest?.status === "skipped") stepStates.parse_rest.status = "pending";
        if (stepStates.ocr_rest?.status === "skipped") stepStates.ocr_rest.status = "pending";
      }
    }
    const mapped = mapLegacyStage(data);
    if (!mapped) return;
    const { step, status, done, total } = mapped;
    const meta = (typeof done === "number" && typeof total === "number" && total > 0)
      ? `${done}/${total} ${t("page_unit")}`
      : "";
    if (!stepStates[step]) stepStates[step] = { status: "pending", meta: "" };
    // Never regress an already completed step back to active unless counting higher.
    if (!(stepStates[step].status === "done" && status === "active" && !meta)) {
      stepStates[step].status = status;
    }
    if (meta) stepStates[step].meta = meta;
    if (step === "ai_translate" && stepStates.pre_analyze?.status === "active") {
      stepStates.pre_analyze.status = "done";
    }
    renderAllSteppers();
    const lbl = stepLabel(step);
    const pct = meta || `${Math.min(pipelinePageCount, 0)} / ${pipelinePageCount} ${t("page_unit")}`;
    const rsText = el("rsText"), rsPct = el("rsPct");
    if (pipelineFirstReady) {
      if (rsText) rsText.textContent = pipelineFastStart ? `${t("stage_fast_ready")} · ${lbl}` : lbl;
      if (rsPct && meta) rsPct.textContent = meta;
    } else if (el("rlSub")) {
      el("rlSub").textContent = meta ? `${lbl} (${meta})` : lbl;
    }
    return { label: lbl, meta, step, status };
  }

  function onPageReady(doneCount, totalCount) {
    pipelineFirstReady = true;
    pipelinePageCount = Math.max(1, totalCount || pipelinePageCount);
    const ov = el("rightLoadingOverlay");
    if (ov) ov.classList.remove("active");
    if (stepStates.ai_translate) {
      stepStates.ai_translate.status = doneCount >= pipelinePageCount ? "done" : "active";
      stepStates.ai_translate.meta = `${doneCount}/${pipelinePageCount} ${t("page_unit")}`;
    }
    renderAllSteppers();
    const bar = el("rightStageBar");
    if (bar && doneCount < pipelinePageCount) {
      bar.classList.add("active");
      const rsText = el("rsText"), rsPct = el("rsPct");
      if (rsText) rsText.textContent = pipelineFastStart ? t("stage_fast_ready") : stepLabel("ai_translate");
      if (rsPct) rsPct.textContent = `${doneCount} / ${pipelinePageCount} ${t("page_unit")}`;
    }
  }

  function onJobCompleted() {
    for (const k of STEP_KEYS) {
      if (stepStates[k] && stepStates[k].status !== "skipped") stepStates[k].status = "done";
    }
    renderAllSteppers();
    closeStepperPopover();
    reviewCursor = 0;
    reviewDismissed = false;
    refreshReviewUI(true);
  }

  function onJobError() {
    closeStepperPopover();
  }

  function toggleStepperPopover() {
    const pop = el("stepperPopover");
    if (!pop) return;
    renderAllSteppers();
    pop.classList.toggle("open");
  }

  function closeStepperPopover() {
    const pop = el("stepperPopover");
    if (pop) pop.classList.remove("open");
  }

  /* ---------------- Guided Review Queue (Last-5% Polish) ---------------- */
  function reviewKey(blockId) {
    const h = host();
    return `${h.getJobId ? h.getJobId() : ""}:${h.getDstLang ? h.getDstLang() : ""}:${blockId}`;
  }

  function collectReviewItems() {
    const ir = host().getIrDoc ? host().getIrDoc() : null;
    if (!ir || !Array.isArray(ir.pages)) return [];
    const items = [];
    for (const p of ir.pages) {
      if (p.page_bypass_original) continue;
      for (const b of (p.blocks || [])) {
        if (b.locked || b.erased) continue;
        const cats = [];
        const badges = [];
        const ws = b.warnings || [];
        const tr = b.typeset_result || null;
        if ((tr && tr.warning) || ws.includes("WARN_OVERFLOW")) {
          cats.push("warn");
          badges.push({ text: t("tag_overflow"), cls: "tag-red" });
        }
        if (ws.includes("WARN_TRANSLATE_FALLBACK")) {
          cats.push("warn");
          badges.push({ text: t("tag_fallback"), cls: "tag-red" });
        }
        if (ws.includes("WARN_TERM_MISS")) {
          cats.push("warn");
          badges.push({ text: t("tag_term"), cls: "" });
        }
        const origFs = Number(b.style?.font_size || 0);
        const fitFs = tr ? Number(tr.fitted_font_size || origFs) : origFs;
        if (origFs >= 6 && fitFs > 0 && (fitFs / origFs) < 0.65) {
          cats.push("shrink");
          badges.push({ text: t("tag_shrink", { pct: Math.round((fitFs / origFs) * 100) }), cls: "" });
        }
        if (b.llm_compressed) {
          cats.push("compressed");
          badges.push({ text: t("tag_compressed"), cls: "tag-blue" });
        }
        if (badges.length) {
          items.push({
            pageIndex: p.page_index,
            block: b,
            cats: Array.from(new Set(cats)),
            badges,
            checked: reviewedKeys.has(reviewKey(b.id)),
          });
        }
      }
    }
    return items;
  }

  function filteredItems(all) {
    if (reviewFilter === "all") return all;
    return all.filter((it) => it.cats.includes(reviewFilter));
  }

  function focusReviewItem(item) {
    if (!item || !item.block) return;
    const h = host();
    if (h.selectBlock) h.selectBlock(item.block);
    const box = document.querySelector(`.dst-box[data-block-id="${CSS.escape(item.block.id)}"]`);
    if (box) box.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  function hideReviewBar() {
    const bar = el("reviewGuideBar");
    if (bar) bar.classList.remove("active");
  }

  function refreshReviewUI(showBarIfAny) {
    const all = collectReviewItems();
    const pending = all.filter((it) => !it.checked);
    const btn = el("btnWarn"), cnt = el("warnCount");
    if (cnt) cnt.textContent = String(pending.length);
    if (btn) {
      btn.style.display = all.length > 0 ? "inline-flex" : "none";
      const firstNode = btn.childNodes[0];
      if (firstNode && firstNode.nodeType === 3) firstNode.textContent = t("btn_warn_prefix");
    }
    const bar = el("reviewGuideBar");
    if (bar) {
      if (pending.length === 0 || reviewDismissed) {
        bar.classList.remove("active");
      } else if (showBarIfAny || bar.classList.contains("active")) {
        bar.classList.add("active");
        if (reviewCursor >= pending.length) reviewCursor = 0;
        const cur = pending[reviewCursor];
        const bEl = el("rgBadgeText"), cEl = el("rgCurText"), iEl = el("rgIdx");
        if (bEl) bEl.textContent = `${pending.length} ${t("review_left")}`;
        if (cEl && cur) {
          const tagTxt = cur.badges.map((x) => x.text).join(" · ");
          cEl.textContent = `${t("page_n", { n: cur.pageIndex + 1 })} · ${tagTxt}`;
        }
        if (iEl) iEl.textContent = `${reviewCursor + 1} / ${pending.length}`;
        const mBtn = el("rgBtnMark"), lBtn = el("rgBtnList");
        if (mBtn) mBtn.textContent = `✓ ${t("review_mark")}`;
        if (lBtn) lBtn.textContent = t("review_list");
      }
    }
    const panel = el("warnPanel");
    if (panel && panel.classList.contains("open")) renderReviewDrawer(all);
  }

  function jumpReview(delta) {
    const pending = collectReviewItems().filter((it) => !it.checked);
    if (!pending.length) { hideReviewBar(); return; }
    reviewCursor = (reviewCursor + delta + pending.length) % pending.length;
    const item = pending[reviewCursor];
    refreshReviewUI(true);
    focusReviewItem(item);
  }

  function markCurrentReviewed() {
    const pending = collectReviewItems().filter((it) => !it.checked);
    if (!pending.length) { hideReviewBar(); return; }
    const cur = pending[Math.min(reviewCursor, pending.length - 1)];
    if (cur) reviewedKeys.add(reviewKey(cur.block.id));
    const nextPending = collectReviewItems().filter((it) => !it.checked);
    if (!nextPending.length) {
      refreshReviewUI(false);
      if (host().setStatus) host().setStatus(t("review_done_all"), "done");
      return;
    }
    if (reviewCursor >= nextPending.length) reviewCursor = 0;
    refreshReviewUI(true);
    focusReviewItem(nextPending[reviewCursor]);
  }

  function setReviewFilter(cat) {
    reviewFilter = cat || "all";
    renderReviewDrawer();
  }

  function renderReviewDrawer(precollected) {
    const box = el("warnList");
    if (!box) return;
    const all = precollected || collectReviewItems();
    const filtersEl = el("rvFilters");
    if (filtersEl) {
      const counts = {
        all: all.length,
        warn: all.filter((x) => x.cats.includes("warn")).length,
        shrink: all.filter((x) => x.cats.includes("shrink")).length,
        compressed: all.filter((x) => x.cats.includes("compressed")).length,
      };
      const defs = [
        ["all", t("filter_all")],
        ["warn", t("filter_warn")],
        ["shrink", t("filter_shrink")],
        ["compressed", t("filter_comp")],
      ];
      filtersEl.innerHTML = "";
      for (const [k, label] of defs) {
        const b = document.createElement("button");
        b.className = "rv-tab" + (reviewFilter === k ? " active" : "");
        b.textContent = `${label} (${counts[k]})`;
        b.onclick = () => setReviewFilter(k);
        filtersEl.appendChild(b);
      }
    }
    const list = filteredItems(all);
    box.innerHTML = "";
    if (!list.length) {
      const empty = document.createElement("div");
      empty.className = "warn-item";
      empty.textContent = t("review_empty");
      box.appendChild(empty);
      return;
    }
    const byPage = new Map();
    for (const it of list) {
      if (!byPage.has(it.pageIndex)) byPage.set(it.pageIndex, []);
      byPage.get(it.pageIndex).push(it);
    }
    for (const [pIdx, items] of byPage.entries()) {
      const head = document.createElement("div");
      head.className = "warn-page-row";
      const lb = document.createElement("span");
      lb.textContent = `${t("page_n", { n: pIdx + 1 })} · ${items.length}`;
      const btn = document.createElement("button");
      btn.className = "secondary";
      btn.textContent = t("retranslate_page");
      btn.onclick = (ev) => { ev.stopPropagation(); if (typeof window.retranslatePage === "function") window.retranslatePage(pIdx); };
      head.appendChild(lb);
      head.appendChild(btn);
      box.appendChild(head);
      for (const it of items) {
        const card = document.createElement("div");
        card.className = "warn-item rv-card" + (it.checked ? " rv-checked" : "");
        const top = document.createElement("div");
        top.className = "rv-top";
        const tags = document.createElement("div");
        tags.className = "rv-tags";
        for (const bg of it.badges) {
          const sp = document.createElement("span");
          sp.className = "wtag" + (bg.cls ? ` ${bg.cls}` : "");
          sp.textContent = bg.text;
          tags.appendChild(sp);
        }
        const chk = document.createElement("button");
        chk.className = "rv-chk-btn";
        chk.textContent = it.checked ? "✓" : t("review_mark");
        chk.onclick = (ev) => {
          ev.stopPropagation();
          const k = reviewKey(it.block.id);
          if (reviewedKeys.has(k)) reviewedKeys.delete(k); else reviewedKeys.add(k);
          refreshReviewUI();
        };
        top.appendChild(tags);
        top.appendChild(chk);
        const snip = document.createElement("div");
        snip.className = "rv-snippet";
        snip.textContent = (it.block.dst_text || it.block.src_text || it.block.id).replace(/\s+/g, " ").slice(0, 72);
        card.appendChild(top);
        card.appendChild(snip);
        card.onclick = () => focusReviewItem(it);
        box.appendChild(card);
      }
    }
  }

  function dismissReviewBar() {
    reviewDismissed = true;
    hideReviewBar();
  }

  function init() {
    applyUrlPresets();
    setUiLang(detectInitialUiLang(), false);
  }

  window.WorkbenchUX = {
    init,
    t,
    setUiLang,
    getUiLang: () => uiLang,
    startPipeline,
    onStageEvent,
    onPageReady,
    onJobCompleted,
    onJobError,
    toggleStepperPopover,
    closeStepperPopover,
    collectReviewItems,
    refreshReviewUI,
    renderReviewDrawer,
    jumpReview,
    markCurrentReviewed,
    dismissReviewBar,
    hideReviewBar,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
