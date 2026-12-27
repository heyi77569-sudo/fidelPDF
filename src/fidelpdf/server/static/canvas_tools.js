/* FidelPDF Phase 1 Canvas Rescue & Interaction Engine (Zero-Build Vanilla JS) */
(function () {
  "use strict";

  const H = () => window.FidelCanvasHost;
  const SNAP_TOL_PT = 4.0;

  let toolMode = "select"; // "select" | "split" | "painter"
  let selectedIds = new Set();
  let selectedPageIdx = null;
  let historyMeta = { can_undo: false, can_redo: false, undo_label: null, redo_label: null };
  let copiedStyle = null;
  let peeking = false;
  let inlineEditor = null;
  let toastTimer = null;
  let splitGuideEl = null;
  let splitTargetBlock = null;
  let splitTargetEl = null;
  let splitLastClient = null;
  let splitHoverAxis = "horizontal";
  let splitHoverPosPt = null;
  let splitShiftHeld = false;
  let busyAction = false;
  let groupNudgeTimer = null;
  let groupNudgePending = null;

  function el(id) { return document.getElementById(id); }

  /* ---------------- Toast with inline Undo / Action ---------------- */
  function showToast(msg, actions) {
    const box = el("canvasToast");
    if (!box) return;
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    box.innerHTML = "";
    const txt = document.createElement("span");
    txt.textContent = msg;
    box.appendChild(txt);
    for (const act of (actions || [])) {
      const btn = document.createElement("button");
      btn.className = "toast-act" + (act.secondary ? " sec" : "");
      btn.textContent = act.label;
      btn.onclick = () => { hideToast(); act.onClick(); };
      box.appendChild(btn);
    }
    box.classList.add("visible");
    toastTimer = setTimeout(hideToast, 4600);
  }
  function hideToast() {
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
    const box = el("canvasToast");
    if (box) box.classList.remove("visible");
  }

  /* ---------------- Mode Banner & Floating Dock ---------------- */
  function setModeBanner(text, onCancel) {
    const bn = el("canvasModeBanner");
    if (!bn) return;
    if (!text) { bn.classList.remove("visible"); bn.innerHTML = ""; return; }
    bn.innerHTML = "";
    const sp = document.createElement("span");
    sp.textContent = text;
    bn.appendChild(sp);
    if (onCancel) {
      const bt = document.createElement("button");
      bt.textContent = "退出 (Esc)";
      bt.onclick = onCancel;
      bn.appendChild(bt);
    }
    bn.classList.add("visible");
  }

  function setToolMode(next) {
    closeInlineEditor(false);
    clearSplitGuide();
    toolMode = next || "select";
    if (toolMode !== "painter") copiedStyle = null;
    const rb = el("rightBody");
    if (rb) {
      rb.classList.toggle("tool-split", toolMode === "split");
      rb.classList.toggle("tool-painter", toolMode === "painter");
    }
    const btnSel = el("dockSelect"), btnSpl = el("dockSplit"), btnPnt = el("dockPainter");
    if (btnSel) btnSel.classList.toggle("active", toolMode === "select");
    if (btnSpl) btnSpl.classList.toggle("active", toolMode === "split");
    if (btnPnt) btnPnt.classList.toggle("active", toolMode === "painter");
    if (toolMode === "split") {
      hideFloatBar();
      setModeBanner("✂ 拆分刀：移到块上点击横切 · 按住 Shift 竖切分列", () => setToolMode("select"));
    } else if (toolMode === "painter") {
      hideFloatBar();
      setModeBanner("🖌 格式刷：点击目标译文块一键套用样式", () => setToolMode("select"));
    } else if (!peeking) {
      setModeBanner(null);
      updateFloatBar();
    }
  }

  function updateHistoryUI(meta) {
    if (meta && typeof meta === "object") historyMeta = meta;
    const u = el("dockUndo"), r = el("dockRedo");
    if (u) {
      u.disabled = !historyMeta.can_undo;
      u.title = historyMeta.undo_label ? `撤销：${historyMeta.undo_label} (⌘Z)` : "暂无可撤销操作 (⌘Z)";
    }
    if (r) {
      r.disabled = !historyMeta.can_redo;
      r.title = historyMeta.redo_label ? `重做：${historyMeta.redo_label} (⇧⌘Z)` : "暂无可重做操作 (⇧⌘Z)";
    }
  }

  function applyServerPageUpdates(data, preferredSelectId) {
    const host = H();
    const irDoc = host.getIrDoc();
    if (!irDoc || !data) return;
    if (typeof data.ir_revision === "number") host.setIrRevision(data.ir_revision);
    if (data.history) updateHistoryUI(data.history);
    const pages = Array.isArray(data.updated_pages) ? data.updated_pages : (data.page ? [data.page] : []);
    for (const up of pages) {
      const idx = irDoc.pages.findIndex(p => p.page_index === up.page_index);
      if (idx >= 0) irDoc.pages[idx] = up;
      host.drawPageOverlay(up);
      host.refreshRightPageImage(up.page_index);
    }
    host.updateWarnBadge();
    if (preferredSelectId) {
      for (const up of pages) {
        const found = (up.blocks || []).find(b => b.id === preferredSelectId);
        if (found) {
          clearMultiSelect(false);
          host.selectBlock(found);
          return;
        }
      }
    }
    const cur = host.getSelectedBlock();
    if (cur) {
      let fresh = null;
      for (const p of irDoc.pages) {
        const f = (p.blocks || []).find(b => b.id === cur.id);
        if (f) { fresh = f; break; }
      }
      if (fresh) { host.setSelectedBlock(fresh); host.syncInspector(fresh); }
      else { host.closeInspector(); }
    }
    updateFloatBar();
  }

  /* ---------------- Backend Rescue API Actions ---------------- */
  async function doHistoryStep(dir) {
    const host = H();
    const jobId = host.getJobId(), lang = host.getDstLang();
    if (!jobId || busyAction) return;
    if (dir === "undo" && !historyMeta.can_undo) return;
    if (dir === "redo" && !historyMeta.can_redo) return;
    busyAction = true;
    closeInlineEditor(false);
    try {
      await host.flushAllPendingEdits();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/history/${dir}?lang=${encodeURIComponent(lang)}`, { method: "POST" });
      const data = await res.json();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      if (!res.ok) return host.setStatus((dir === "undo" ? "撤销失败: " : "重做失败: ") + (data.message || res.status), "err");
      clearMultiSelect(false);
      applyServerPageUpdates(data);
      const lbl = data.action_label || "";
      showToast(dir === "undo" ? `已撤销：${lbl}` : `已重做：${lbl}`, dir === "undo" && historyMeta.can_redo
        ? [{ label: "重做", secondary: true, onClick: () => doHistoryStep("redo") }] : []);
      host.setStatus(dir === "undo" ? `已撤销：${lbl}` : `已重做：${lbl}`, "done");
    } catch (err) {
      host.setStatus("历史操作异常: " + err.message, "err");
    } finally { busyAction = false; }
  }

  async function sampleBgForBlock(blk) {
    const host = H();
    const b = blk || host.getSelectedBlock();
    const jobId = host.getJobId(), lang = host.getDstLang();
    if (!jobId || !b || b.locked || b.erased || busyAction) return;
    busyAction = true;
    try {
      await host.flushAllPendingEdits();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/blocks/${encodeURIComponent(b.id)}/sample-bg`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang, apply: true }),
      });
      const data = await res.json();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      if (!res.ok) return host.setStatus("吸色遮底失败: " + (data.message || res.status), "err");
      applyServerPageUpdates(data, b.id);
      const rgb = data.sampled_rgb || [255, 255, 255];
      showToast(`已吸取周边底色 rgb(${rgb.join(",")}) 遮盖残影`, [{ label: "撤销", onClick: () => doHistoryStep("undo") }]);
    } catch (err) { host.setStatus("吸色异常: " + err.message, "err"); }
    finally { busyAction = false; }
  }

  async function togglePageBypass(pageIndex) {
    const host = H();
    const jobId = host.getJobId(), lang = host.getDstLang(), irDoc = host.getIrDoc();
    if (!jobId || !irDoc || busyAction) return;
    const pg = irDoc.pages.find(p => p.page_index === pageIndex);
    if (!pg) return;
    const nextBypass = !pg.page_bypass_original;
    busyAction = true;
    try {
      await host.flushAllPendingEdits();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/pages/${pageIndex}/mode`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang, bypass_original: nextBypass }),
      });
      const data = await res.json();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      if (!res.ok) return host.setStatus("切页模式失败: " + (data.message || res.status), "err");
      if (nextBypass) { clearMultiSelect(false); host.closeInspector(); }
      applyServerPageUpdates(data);
      showToast(nextBypass ? `第 ${pageIndex + 1} 页已切换为保留原稿` : `第 ${pageIndex + 1} 页已恢复译文`, [
        { label: "撤销", onClick: () => doHistoryStep("undo") },
      ]);
    } catch (err) { host.setStatus("切页模式异常: " + err.message, "err"); }
    finally { busyAction = false; }
  }

  async function eraseBlocks(blocks, erasedFlag) {
    const host = H();
    const list = (blocks || []).filter(Boolean);
    if (!list.length) return;
    closeInlineEditor(false);
    await host.sendPatch(list.map(b => ({ id: b.id, erased: Boolean(erasedFlag) })));
    if (erasedFlag) {
      clearMultiSelect(false);
      host.closeInspector();
      showToast(list.length === 1 ? `已彻底擦除 ${list[0].id}` : `已批量擦除 ${list.length} 个块`, [
        { label: "撤销", onClick: () => doHistoryStep("undo") },
      ]);
    } else {
      showToast("已恢复译文块");
    }
  }

  async function restoreBlocksOriginal(blocks, lockFlag) {
    const host = H();
    const list = (blocks || []).filter(Boolean);
    if (!list.length) return;
    closeInlineEditor(false);
    await host.sendPatch(list.map(b => ({ id: b.id, locked: Boolean(lockFlag) })));
    if (list.length > 1) clearMultiSelect(false);
    showToast(
      lockFlag
        ? (list.length === 1 ? `已还原原图 (${list[0].id})` : `已批量还原 ${list.length} 个块为原图`)
        : "已解锁为可编辑译文",
      [{ label: "撤销", onClick: () => doHistoryStep("undo") }]
    );
  }

  async function mergeSelectedBlocks(retranslate) {
    const host = H();
    const jobId = host.getJobId(), lang = host.getDstLang();
    const blks = getMultiSelectedBlocks();
    if (!jobId || blks.length < 2 || selectedPageIdx === null || busyAction) return;
    busyAction = true;
    try {
      await host.flushAllPendingEdits();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      host.setStatus(retranslate ? `正在合并 ${blks.length} 个块并 AI 重译...` : `正在合并 ${blks.length} 个块...`, "live");
      const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/pages/${selectedPageIdx}/blocks/merge`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lang, block_ids: blks.map(b => b.id), retranslate: Boolean(retranslate) }),
      });
      const data = await res.json();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      if (!res.ok) {
        showToast(data.message || "合并失败");
        return host.setStatus("合并失败: " + (data.message || res.status), "err");
      }
      clearMultiSelect(false);
      applyServerPageUpdates(data, data.merged_block_id);
      showToast(retranslate ? `已合并 ${blks.length} 块并完成重译` : `已合并 ${blks.length} 块`, [
        { label: "撤销", onClick: () => doHistoryStep("undo") },
      ]);
      host.setStatus("合并完成", "done");
    } catch (err) { host.setStatus("合并异常: " + err.message, "err"); }
    finally { busyAction = false; }
  }

  async function splitBlockAction(blk, axis, splitPosPt, cursorIndex, retranslate) {
    const host = H();
    const jobId = host.getJobId(), lang = host.getDstLang();
    if (!jobId || !blk || blk.locked || blk.erased || busyAction) return;
    busyAction = true;
    try {
      await host.flushAllPendingEdits();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      host.setStatus("正在拆分块...", "live");
      const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/blocks/${encodeURIComponent(blk.id)}/split`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lang,
          axis: axis || "horizontal",
          split_pos_pt: splitPosPt ?? null,
          cursor_index: cursorIndex ?? null,
          retranslate: Boolean(retranslate),
        }),
      });
      const data = await res.json();
      if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
      if (!res.ok) {
        showToast(data.message || "无法拆分此块");
        return host.setStatus("拆分失败: " + (data.message || res.status), "err");
      }
      setToolMode("select");
      const ids = Array.isArray(data.block_ids) ? data.block_ids : [blk.id];
      applyServerPageUpdates(data, ids[0]);
      const actions = [{ label: "撤销", onClick: () => doHistoryStep("undo") }];
      if (!retranslate && ids.length === 2) {
        actions.unshift({
          label: "AI重译两块",
          secondary: true,
          onClick: async () => {
            if (busyAction || host.getJobId() !== jobId || host.getDstLang() !== lang) return;
            busyAction = true;
            host.setStatus("正在 AI 重译拆分后的两块...", "live");
            try {
              for (const bid of ids) {
                const rr = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/blocks/${encodeURIComponent(bid)}/retranslate`, {
                  method: "POST", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ lang, instruction: "" }),
                });
                if (!rr.ok) {
                  const errD = await rr.json().catch(() => ({}));
                  host.setStatus("重译失败: " + (errD.message || rr.status), "err");
                  showToast("部分块重译失败，请重试");
                  return;
                }
              }
              if (host.getJobId() !== jobId || host.getDstLang() !== lang) return;
              const irRes = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/ir?lang=${encodeURIComponent(lang)}`);
              if (irRes.ok && host.getJobId() === jobId && host.getDstLang() === lang) {
                const latest = await irRes.json();
                const pgIdx = (data.updated_pages && data.updated_pages[0]) ? data.updated_pages[0].page_index : 0;
                const pg = (latest.pages || []).find(p => p.page_index === pgIdx);
                if (pg) applyServerPageUpdates({ ir_revision: latest.ir_revision, history: latest.history, updated_pages: [pg] }, ids[0]);
                showToast("已完成两块重译");
                host.setStatus("两块重译完成", "done");
              }
            } catch (err) {
              host.setStatus("重译异常: " + err.message, "err");
            } finally { busyAction = false; }
          },
        });
      }
      showToast("已拆分为 2 个独立块", actions);
      host.setStatus("拆分完成", "done");
    } catch (err) { host.setStatus("拆分异常: " + err.message, "err"); }
    finally { busyAction = false; }
  }

  async function splitAtCursor() {
    const host = H();
    const b = host.getSelectedBlock();
    const ta = el("insText");
    if (!b || b.locked || !ta) return;
    const pos = ta.selectionStart ?? 0;
    if (!(pos > 0 && pos < (ta.value || "").length)) {
      showToast("请先把光标点在译文中间的切分位置");
      return;
    }
    await splitBlockAction(b, "cursor", null, pos, false);
  }

  async function alignSelectedBlocks(mode) {
    const host = H();
    const blks = getMultiSelectedBlocks().filter(b => !b.locked && !b.erased);
    if (blks.length < 2) return;
    const patches = [];
    if (mode === "left") {
      const minX = Math.min(...blks.map(b => b.layout_bbox[0]));
      for (const b of blks) {
        const w = b.layout_bbox[2] - b.layout_bbox[0];
        patches.push({ id: b.id, layout_bbox: [minX, b.layout_bbox[1], minX + w, b.layout_bbox[3]] });
      }
    } else if (mode === "top") {
      const minY = Math.min(...blks.map(b => b.layout_bbox[1]));
      for (const b of blks) {
        const h = b.layout_bbox[3] - b.layout_bbox[1];
        patches.push({ id: b.id, layout_bbox: [b.layout_bbox[0], minY, b.layout_bbox[2], minY + h] });
      }
    } else if (mode === "fontsize") {
      const refFs = blks[0].typeset_result ? blks[0].typeset_result.fitted_font_size : blks[0].style.font_size;
      for (const b of blks) patches.push({ id: b.id, font_size: refFs });
    }
    if (patches.length) {
      await host.sendPatch(patches);
      showToast(mode === "left" ? "已批量左对齐" : mode === "top" ? "已批量顶对齐" : "已统一字号", [
        { label: "撤销", onClick: () => doHistoryStep("undo") },
      ]);
    }
  }

  function startFormatPainter(blk) {
    const host = H();
    const b = blk || host.getSelectedBlock();
    if (!b) {
      showToast("请先选中一个样板块，再开启格式刷");
      return;
    }
    const fs = b.typeset_result ? b.typeset_result.fitted_font_size : b.style.font_size;
    copiedStyle = {
      font_family: b.style.font_family || "sans",
      font_size: fs,
      is_bold: !!b.style.is_bold,
      is_italic: !!b.style.is_italic,
      is_underline: !!b.style.is_underline,
      align: b.style.align || "left",
      valign: b.style.valign || "top",
      color_rgb: [...(b.style.color_rgb || [29, 29, 31])],
      bg_color_rgb: (b.user_edited && Array.isArray(b.style.bg_color_rgb)) ? [...b.style.bg_color_rgb] : null,
    };
    setToolMode("painter");
  }

  async function applyFormatPainter(targetBlock) {
    if (!copiedStyle || !targetBlock || targetBlock.locked || targetBlock.erased) return;
    const host = H();
    await host.sendPatch([{ id: targetBlock.id, ...copiedStyle }]);
    showToast(`已将格式套用到 ${targetBlock.id}`, [{ label: "撤销", onClick: () => doHistoryStep("undo") }]);
  }

  /* ---------------- Multi-Select State & Helpers ---------------- */
  function getMultiSelectedBlocks() {
    const host = H();
    const irDoc = host.getIrDoc();
    if (!irDoc || selectedPageIdx === null || !selectedIds.size) return [];
    const pg = irDoc.pages.find(p => p.page_index === selectedPageIdx);
    if (!pg) return [];
    return (pg.blocks || []).filter(b => selectedIds.has(b.id));
  }

  function paintMultiSelectClasses() {
    document.querySelectorAll(".dst-box.multi-selected").forEach(n => n.classList.remove("multi-selected"));
    document.querySelectorAll(".src-box.multi-active").forEach(n => n.classList.remove("multi-active"));
    for (const id of selectedIds) {
      const db = document.querySelector(`.dst-box[data-block-id="${CSS.escape(id)}"]`);
      if (db) db.classList.add("multi-selected");
      const sb = el(`src-${id}`);
      if (sb) sb.classList.add("multi-active");
    }
  }

  function clearMultiSelect(refreshBar) {
    selectedIds.clear();
    selectedPageIdx = null;
    paintMultiSelectClasses();
    if (refreshBar !== false) updateFloatBar();
  }

  function toggleMultiBlock(page, b) {
    const host = H();
    if (selectedPageIdx !== null && selectedPageIdx !== page.page_index) {
      selectedIds.clear();
    }
    const curSingle = host.getSelectedBlock();
    if (!selectedIds.size && curSingle && curSingle.id !== b.id) {
      const curPg = host.findPageForBlock(curSingle.id);
      if (curPg && curPg.page_index === page.page_index) {
        selectedIds.add(curSingle.id);
      }
    }
    selectedPageIdx = page.page_index;
    if (selectedIds.has(b.id)) selectedIds.delete(b.id);
    else selectedIds.add(b.id);

    if (selectedIds.size <= 1) {
      const remainId = [...selectedIds][0];
      clearMultiSelect(false);
      if (remainId) {
        const rb = (page.blocks || []).find(x => x.id === remainId);
        if (rb) host.selectBlock(rb);
      } else {
        host.closeInspector();
      }
      return;
    }
    host.closeInspector();
    paintMultiSelectClasses();
    updateFloatBar();
  }

  /* ---------------- Context Floating Action Bar ---------------- */
  function ensureFloatBar() {
    let bar = el("ctxFloatBar");
    const rb = el("rightBody");
    if (!bar && rb) {
      bar = document.createElement("div");
      bar.id = "ctxFloatBar";
      bar.onmousedown = (e) => e.stopPropagation();
      bar.onclick = (e) => e.stopPropagation();
      rb.appendChild(bar);
    }
    return bar;
  }

  function hideFloatBar() {
    const bar = el("ctxFloatBar");
    if (bar) bar.classList.remove("open");
  }

  function addBarBtn(bar, label, cls, title, onClick) {
    const btn = document.createElement("button");
    btn.className = "cf-btn" + (cls ? " " + cls : "");
    btn.textContent = label;
    if (title) btn.title = title;
    btn.onclick = (e) => { e.stopPropagation(); onClick(); };
    bar.appendChild(btn);
  }
  function addBarSep(bar) {
    const s = document.createElement("span");
    s.className = "cf-sep";
    bar.appendChild(s);
  }

  function positionFloatBar(bar, anchorRects) {
    const rb = el("rightBody");
    if (!rb || !anchorRects.length) return;
    const rbRect = rb.getBoundingClientRect();
    let minL = Infinity, minT = Infinity, maxR = -Infinity, maxB = -Infinity;
    for (const r of anchorRects) {
      minL = Math.min(minL, r.left - rbRect.left + rb.scrollLeft);
      minT = Math.min(minT, r.top - rbRect.top + rb.scrollTop);
      maxR = Math.max(maxR, r.right - rbRect.left + rb.scrollLeft);
      maxB = Math.max(maxB, r.bottom - rbRect.top + rb.scrollTop);
    }
    bar.style.left = "0px";
    bar.style.top = "0px";
    bar.classList.add("open");
    const bw = bar.offsetWidth || 320;
    const bh = bar.offsetHeight || 34;
    let left = (minL + maxR) * 0.5 - bw * 0.5;
    const minLeft = rb.scrollLeft + 10;
    const maxLeft = rb.scrollLeft + Math.max(20, rb.clientWidth - bw - 14);
    left = Math.max(minLeft, Math.min(maxLeft, left));
    let top = minT - bh - 10;
    if (top < 8) top = maxB + 10;
    bar.style.left = Math.round(left) + "px";
    bar.style.top = Math.round(top) + "px";
  }

  function updateFloatBar() {
    const host = H();
    if (!host || toolMode !== "select" || inlineEditor) { hideFloatBar(); return; }
    const bar = ensureFloatBar();
    if (!bar) return;

    const multi = getMultiSelectedBlocks();
    if (multi.length >= 2) {
      bar.innerHTML = "";
      const tag = document.createElement("span");
      tag.className = "cf-tag";
      tag.textContent = `已选 ${multi.length} 块`;
      bar.appendChild(tag);
      addBarBtn(bar, "合并并重译", "primary", "合并为一段并由 AI 重新翻译", () => mergeSelectedBlocks(true));
      addBarBtn(bar, "仅合并", "", "直接拼接当前译文（不调 AI）", () => mergeSelectedBlocks(false));
      addBarSep(bar);
      addBarBtn(bar, "左齐", "", "按最左侧块对齐", () => alignSelectedBlocks("left"));
      addBarBtn(bar, "顶齐", "", "按最顶部块对齐", () => alignSelectedBlocks("top"));
      addBarBtn(bar, "同字号", "", "统一为首块字号", () => alignSelectedBlocks("fontsize"));
      addBarSep(bar);
      addBarBtn(bar, "批量原图", "", "所选块全部还原原稿", () => restoreBlocksOriginal(multi, true));
      addBarBtn(bar, "批量擦除", "danger", "所选块全部彻底擦除留白", () => eraseBlocks(multi, true));
      const rects = multi
        .map(b => document.querySelector(`.dst-box[data-block-id="${CSS.escape(b.id)}"]`))
        .filter(Boolean)
        .map(n => n.getBoundingClientRect());
      if (rects.length) positionFloatBar(bar, rects);
      else hideFloatBar();
      return;
    }

    const b = host.getSelectedBlock();
    if (!b) { hideFloatBar(); return; }
    const boxEl = document.querySelector(`.dst-box[data-block-id="${CSS.escape(b.id)}"]`);
    if (!boxEl) { hideFloatBar(); return; }

    bar.innerHTML = "";
    if (b.erased) {
      const tag = document.createElement("span");
      tag.className = "cf-tag";
      tag.textContent = "已擦除";
      bar.appendChild(tag);
      addBarBtn(bar, "恢复译文", "primary", "恢复显示译文", () => eraseBlocks([b], false));
      addBarBtn(bar, "还原原图", "", "恢复显示原 PDF 内容", () => restoreBlocksOriginal([b], true));
    } else if (b.locked) {
      const tag = document.createElement("span");
      tag.className = "cf-tag";
      tag.textContent = "🔒 已保留原图";
      bar.appendChild(tag);
      addBarBtn(bar, "解锁编辑", "primary", "解锁并允许编辑译文", () => restoreBlocksOriginal([b], false));
      addBarBtn(bar, "彻底擦除", "danger", "从底板擦除且不画译文", () => eraseBlocks([b], true));
    } else {
      addBarBtn(bar, "✎ 改字", "", "直接在画布上编辑译文（或双击块）", () => openInlineEditor(b, boxEl));
      addBarBtn(bar, "✨ 重译", "", "AI 重新翻译此块", () => host.retranslateSelected());
      addBarBtn(bar, "✂ 拆分", "", "进入拆分刀（支持横切/竖切）", () => setToolMode("split"));
      addBarSep(bar);
      addBarBtn(bar, "↺ 还原原图", "", "保留原 PDF 矢量或原图像素（印章/签名/防伪纹）", () => restoreBlocksOriginal([b], true));
      addBarBtn(bar, "⌫ 擦除", "danger", "彻底抹除噪点/水印，不留原文也不画译文", () => eraseBlocks([b], true));
      addBarBtn(bar, "🎨 吸色", "", "自动吸取周边 3px 底色遮盖残影", () => sampleBgForBlock(b));
      addBarBtn(bar, "🖌 刷样式", "", "复制样式并点击其他块套用", () => startFormatPainter(b));
    }
    positionFloatBar(bar, [boxEl.getBoundingClientRect()]);
  }

  /* ---------------- Double-Click Inline Direct Editor ---------------- */
  function openInlineEditor(b, boxEl) {
    if (!b || b.locked || b.erased || !boxEl) return;
    closeInlineEditor(true);
    hideFloatBar();
    const host = H();
    const vs = host.getViewScale();
    const rov = boxEl.parentElement;
    if (!rov) return;

    const ta = document.createElement("textarea");
    ta.className = "inline-edit-box";
    const origVal = b.dst_text ?? b.src_text ?? "";
    ta.value = origVal;
    const fittedFs = b.typeset_result ? b.typeset_result.fitted_font_size : b.style.font_size;
    const lh = b.typeset_result ? b.typeset_result.fitted_line_height : (b.style.line_height || 1.2);
    const isRot = Math.abs(Number(b.rotation || 0)) > 15;
    const wPx = Math.max(isRot ? 180 : 120, (b.layout_bbox[2] - b.layout_bbox[0]) * vs + 12);
    const hPx = Math.max(26, (b.layout_bbox[3] - b.layout_bbox[1]) * vs);
    const maxLeftPx = Math.max(0, (rov.clientWidth || 600) - wPx - 4);
    ta.style.left = Math.min(maxLeftPx, Math.max(0, b.layout_bbox[0] * vs - 2)) + "px";
    ta.style.top = Math.max(0, b.layout_bbox[1] * vs - 2) + "px";
    ta.style.width = wPx + "px";
    ta.style.minHeight = (hPx + 6) + "px";
    ta.style.fontSize = Math.max(10, fittedFs * vs) + "px";
    ta.style.lineHeight = String(lh);
    ta.style.fontWeight = b.style.is_bold ? "700" : "400";
    ta.style.fontStyle = b.style.is_italic ? "italic" : "normal";
    ta.style.textAlign = b.style.align || "left";
    ta.style.color = `rgb(${(b.style.color_rgb || [29, 29, 31]).join(",")})`;
    ta.style.fontFamily = b.style.font_family === "serif"
      ? "'SimSun','Songti SC','Times New Roman',serif"
      : b.style.font_family === "mono" ? "'Courier New',Consolas,monospace"
        : "'PingFang SC','Microsoft YaHei',-apple-system,sans-serif";

    const autoResize = () => {
      ta.style.height = "auto";
      ta.style.height = Math.max(hPx + 6, ta.scrollHeight + 4) + "px";
    };
    ta.addEventListener("input", () => {
      autoResize();
      const insTa = el("insText");
      if (insTa) insTa.value = ta.value;
    });
    ta.addEventListener("mousedown", (e) => e.stopPropagation());
    ta.addEventListener("click", (e) => e.stopPropagation());
    ta.addEventListener("keydown", (e) => {
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); closeInlineEditor(false); }
      else if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); closeInlineEditor(true); }
    });
    ta.addEventListener("blur", () => { closeInlineEditor(true); });

    rov.appendChild(ta);
    inlineEditor = { ta, block: b, origVal };
    autoResize();
    ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);
  }

  function closeInlineEditor(commit) {
    if (!inlineEditor) return;
    const { ta, block, origVal } = inlineEditor;
    inlineEditor = null;
    const nextVal = ta.value;
    ta.remove();
    const host = H();
    if (commit && nextVal !== origVal) {
      block.dst_text = nextVal;
      const insTa = el("insText");
      if (insTa) { insTa.value = nextVal; insTa.classList.remove("dirty"); }
      host.sendPatch([{ id: block.id, dst_text: nextVal }]);
    } else {
      if (!commit) {
        const insTa = el("insText");
        if (insTa) { insTa.value = origVal; insTa.classList.remove("dirty"); }
      }
      updateFloatBar();
    }
  }

  /* ---------------- Magnetic Snap Guides (4pt tolerance, Alt disables) ---------------- */
  function clearSnapGuides() {
    document.querySelectorAll(".snap-guide-v, .snap-guide-h").forEach(n => n.remove());
  }

  function renderSnapGuides(pageIndex, xs, ys) {
    clearSnapGuides();
    const rov = el(`right-ov-${pageIndex}`);
    if (!rov) return;
    const vs = H().getViewScale();
    for (const x of xs) {
      const g = document.createElement("div");
      g.className = "snap-guide-v";
      g.style.left = (x * vs) + "px";
      rov.appendChild(g);
    }
    for (const y of ys) {
      const g = document.createElement("div");
      g.className = "snap-guide-h";
      g.style.top = (y * vs) + "px";
      rov.appendChild(g);
    }
  }

  function computeSnap(page, movingIds, nb, mode, altKey) {
    if (!page || altKey) { clearSnapGuides(); return nb; }
    const skip = movingIds instanceof Set ? movingIds : new Set([movingIds]);
    const refX = [page.width * 0.5], refY = [];
    for (const o of (page.blocks || [])) {
      if (skip.has(o.id) || o.erased) continue;
      const b = o.layout_bbox;
      refX.push(b[0], b[2], (b[0] + b[2]) * 0.5);
      refY.push(b[1], b[3], (b[1] + b[3]) * 0.5);
    }
    const out = [...nb];
    const snapX = [], snapY = [];
    const w = out[2] - out[0], h = out[3] - out[1];

    if (mode === "move") {
      let bestDx = SNAP_TOL_PT + 1, hitX = null;
      for (const tx of refX) {
        for (const cur of [out[0], out[2], (out[0] + out[2]) * 0.5]) {
          const d = tx - cur;
          if (Math.abs(d) < Math.abs(bestDx)) { bestDx = d; hitX = tx; }
        }
      }
      if (hitX !== null && Math.abs(bestDx) <= SNAP_TOL_PT) {
        out[0] += bestDx; out[2] = out[0] + w; snapX.push(hitX);
      }
      let bestDy = SNAP_TOL_PT + 1, hitY = null;
      for (const ty of refY) {
        for (const cur of [out[1], out[3], (out[1] + out[3]) * 0.5]) {
          const d = ty - cur;
          if (Math.abs(d) < Math.abs(bestDy)) { bestDy = d; hitY = ty; }
        }
      }
      if (hitY !== null && Math.abs(bestDy) <= SNAP_TOL_PT) {
        out[1] += bestDy; out[3] = out[1] + h; snapY.push(hitY);
      }
    } else {
      if (mode.includes("w") || mode.includes("e")) {
        const edgeIdx = mode.includes("w") ? 0 : 2;
        let best = SNAP_TOL_PT + 1, hit = null;
        for (const tx of refX) {
          const d = tx - out[edgeIdx];
          if (Math.abs(d) < Math.abs(best)) { best = d; hit = tx; }
        }
        if (hit !== null && Math.abs(best) <= SNAP_TOL_PT) { out[edgeIdx] = hit; snapX.push(hit); }
      }
      if (mode.includes("n") || mode.includes("s")) {
        const edgeIdx = mode.includes("n") ? 1 : 3;
        let best = SNAP_TOL_PT + 1, hit = null;
        for (const ty of refY) {
          const d = ty - out[edgeIdx];
          if (Math.abs(d) < Math.abs(best)) { best = d; hit = ty; }
        }
        if (hit !== null && Math.abs(best) <= SNAP_TOL_PT) { out[edgeIdx] = hit; snapY.push(hit); }
      }
    }
    renderSnapGuides(page.page_index, snapX, snapY);
    return out;
  }

  /* ---------------- Multi-Block Group Drag ---------------- */
  function startGroupDrag(ev, page) {
    const blks = getMultiSelectedBlocks().filter(b => !b.locked && !b.erased);
    if (blks.length < 2) return false;
    ev.stopPropagation();
    ev.preventDefault();
    hideFloatBar();
    const host = H();
    const vs = host.getViewScale();
    const sx = ev.clientX, sy = ev.clientY;
    const origs = blks.map(b => ({
      b,
      orig: [...b.layout_bbox],
      el: document.querySelector(`.dst-box[data-block-id="${CSS.escape(b.id)}"]`),
    }));
    const movingIds = new Set(blks.map(b => b.id));
    const groupOrig = [
      Math.min(...origs.map(x => x.orig[0])),
      Math.min(...origs.map(x => x.orig[1])),
      Math.max(...origs.map(x => x.orig[2])),
      Math.max(...origs.map(x => x.orig[3])),
    ];
    let moved = false;

    const onMove = (me) => {
      if (!moved && Math.hypot(me.clientX - sx, me.clientY - sy) < 3) return;
      moved = true;
      const rawDx = (me.clientX - sx) / vs, rawDy = (me.clientY - sy) / vs;
      let gBox = [groupOrig[0] + rawDx, groupOrig[1] + rawDy, groupOrig[2] + rawDx, groupOrig[3] + rawDy];
      gBox = computeSnap(page, movingIds, gBox, "move", me.altKey);
      gBox = host.clampBboxToPage(gBox, page, true);
      const dx = gBox[0] - groupOrig[0], dy = gBox[1] - groupOrig[1];
      for (const item of origs) {
        const nb = [item.orig[0] + dx, item.orig[1] + dy, item.orig[2] + dx, item.orig[3] + dy];
        item.b.layout_bbox = nb;
        if (item.el) {
          item.el.classList.add("dragging");
          item.el.style.left = (nb[0] * vs) + "px";
          item.el.style.top = (nb[1] * vs) + "px";
        }
      }
    };
    const onUp = async () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      clearSnapGuides();
      for (const item of origs) if (item.el) item.el.classList.remove("dragging");
      if (moved) {
        host.setSuppressNextPaneClick();
        await host.sendPatch(origs.map(item => ({ id: item.b.id, layout_bbox: item.b.layout_bbox })));
      }
      updateFloatBar();
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    return true;
  }

  /* ---------------- Marquee Box Drag Selection ---------------- */
  function wireMarqueeOnPage(wrap, pageIndex) {
    if (wrap.dataset.marqueeWired === "1") return;
    wrap.dataset.marqueeWired = "1";
    wrap.addEventListener("mousedown", (ev) => {
      if (ev.button !== 0 || toolMode !== "select" || inlineEditor) return;
      if (ev.target.closest(".dst-box, .handle, .page-tools, #ctxFloatBar")) return;
      const host = H();
      const irDoc = host.getIrDoc();
      const page = irDoc && irDoc.pages.find(p => p.page_index === pageIndex);
      if (!page || page.page_bypass_original) return;
      const rect = wrap.getBoundingClientRect();
      const sx = ev.clientX - rect.left, sy = ev.clientY - rect.top;
      let box = null, dragging = false;

      const onMove = (me) => {
        const cx = me.clientX - rect.left, cy = me.clientY - rect.top;
        if (!dragging && Math.hypot(cx - sx, cy - sy) < 5) return;
        dragging = true;
        if (!box) {
          box = document.createElement("div");
          box.className = "marquee-rect";
          wrap.appendChild(box);
          hideFloatBar();
        }
        const x0 = Math.min(sx, cx), y0 = Math.min(sy, cy);
        const x1 = Math.max(sx, cx), y1 = Math.max(sy, cy);
        box.style.left = x0 + "px"; box.style.top = y0 + "px";
        box.style.width = (x1 - x0) + "px"; box.style.height = (y1 - y0) + "px";

        const vs = host.getViewScale();
        const px0 = x0 / vs, py0 = y0 / vs, px1 = x1 / vs, py1 = y1 / vs;
        selectedIds.clear();
        selectedPageIdx = pageIndex;
        for (const b of (page.blocks || [])) {
          if (b.erased) continue;
          const bb = b.layout_bbox;
          if (Math.min(bb[2], px1) > Math.max(bb[0], px0) && Math.min(bb[3], py1) > Math.max(bb[1], py0)) {
            selectedIds.add(b.id);
          }
        }
        paintMultiSelectClasses();
      };
      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        if (box) box.remove();
        if (!dragging) return;
        host.setSuppressNextPaneClick();
        if (selectedIds.size === 1) {
          const onlyId = [...selectedIds][0];
          clearMultiSelect(false);
          const onlyBlk = (page.blocks || []).find(x => x.id === onlyId);
          if (onlyBlk) host.selectBlock(onlyBlk);
        } else if (selectedIds.size >= 2) {
          host.closeInspector();
          paintMultiSelectClasses();
          updateFloatBar();
        } else {
          clearMultiSelect(true);
        }
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
  }

  /* ---------------- Split Knife Interactive Guide ---------------- */
  function clearSplitGuide() {
    if (splitGuideEl) { splitGuideEl.remove(); splitGuideEl = null; }
    splitTargetBlock = null;
    splitTargetEl = null;
    splitLastClient = null;
    splitHoverPosPt = null;
  }

  function updateSplitGuide(ev, b, db) {
    if (toolMode !== "split" || !b || b.locked || b.erased || !db || !db.isConnected) { clearSplitGuide(); return; }
    const rect = db.getBoundingClientRect();
    const vs = H().getViewScale();
    const axis = (ev.shiftKey || splitShiftHeld) ? "vertical" : "horizontal";
    splitTargetBlock = b;
    splitTargetEl = db;
    splitLastClient = { x: ev.clientX, y: ev.clientY };
    splitHoverAxis = axis;
    if (!splitGuideEl || splitGuideEl.parentElement !== db) {
      if (splitGuideEl) splitGuideEl.remove();
      splitGuideEl = document.createElement("div");
      splitGuideEl.className = "split-guide";
      const tip = document.createElement("span");
      tip.className = "split-guide-tip";
      splitGuideEl.appendChild(tip);
      db.appendChild(splitGuideEl);
    }
    splitGuideEl.className = "split-guide " + (axis === "vertical" ? "vert" : "horiz");
    const tip = splitGuideEl.querySelector(".split-guide-tip");
    if (axis === "vertical") {
      const rx = Math.max(8, Math.min(rect.width - 8, ev.clientX - rect.left));
      splitGuideEl.style.left = rx + "px"; splitGuideEl.style.top = "";
      splitHoverPosPt = b.layout_bbox[0] + rx / vs;
      if (tip) tip.textContent = "竖切分列 · 点击确认";
    } else {
      const ry = Math.max(4, Math.min(rect.height - 4, ev.clientY - rect.top));
      splitGuideEl.style.top = ry + "px"; splitGuideEl.style.left = "";
      splitHoverPosPt = b.layout_bbox[1] + ry / vs;
      if (tip) tip.textContent = "横切拆行 · 按住 Shift 竖切";
    }
  }

  /* ---------------- Hold Space to X-Ray / Peek Original ---------------- */
  function setPeekOriginal(on) {
    const rb = el("rightBody");
    const host = H();
    const jobId = host && host.getJobId();
    if (!rb || !jobId) return;
    if (on === peeking) return;
    peeking = Boolean(on);
    if (peeking) {
      rb.querySelectorAll(".page-wrap").forEach((wrap) => {
        if (!wrap.querySelector(".peek-src-img")) {
          const pIdx = wrap.dataset.pageIndex;
          const leftImg = el(`left-img-${pIdx}`);
          const srcUrl = (leftImg && leftImg.src) || `/api/v1/jobs/${encodeURIComponent(jobId)}/pages/${pIdx}/image?variant=source&scale=2.0`;
          const pImg = document.createElement("img");
          pImg.className = "peek-src-img";
          pImg.src = srcUrl;
          wrap.appendChild(pImg);
        }
      });
      rb.classList.add("peeking-original");
      const btn = el("dockPeek");
      if (btn) btn.classList.add("active");
      setModeBanner("👁 原稿透视对比中 · 松开空格返回");
    } else {
      rb.classList.remove("peeking-original");
      const btn = el("dockPeek");
      if (btn) btn.classList.remove("active");
      if (toolMode === "select") setModeBanner(null);
    }
  }

  /* ---------------- Page Micro Action Bar ---------------- */
  function mountPageTools(page, wrap) {
    if (!wrap) return;
    wrap.classList.toggle("page-bypassed", Boolean(page.page_bypass_original));
    let bar = wrap.querySelector(".page-tools");
    if (!bar) {
      bar = document.createElement("div");
      bar.className = "page-tools";
      wrap.appendChild(bar);
    }
    bar.innerHTML = "";
    const btnRetr = document.createElement("button");
    btnRetr.textContent = "重译此页";
    btnRetr.title = `重新翻译第 ${page.page_index + 1} 页`;
    btnRetr.onclick = (e) => { e.stopPropagation(); H().retranslatePage(page.page_index); };

    const btnBypass = document.createElement("button");
    btnBypass.textContent = page.page_bypass_original ? "✓ 已保留原稿" : "保留原稿";
    btnBypass.title = page.page_bypass_original ? "点击恢复此页译文" : "一键跳过翻译，此页原样保留原 PDF";
    if (page.page_bypass_original) btnBypass.classList.add("active");
    btnBypass.onclick = (e) => { e.stopPropagation(); togglePageBypass(page.page_index); };

    const btnPeek = document.createElement("button");
    btnPeek.textContent = "👁 透视";
    btnPeek.title = "按住透视原稿（也可按住键盘 Space 键）";
    btnPeek.onmousedown = (e) => { e.stopPropagation(); setPeekOriginal(true); };
    btnPeek.onmouseup = () => setPeekOriginal(false);
    btnPeek.onmouseleave = () => { if (peeking) setPeekOriginal(false); };

    bar.appendChild(btnRetr);
    bar.appendChild(btnBypass);
    bar.appendChild(btnPeek);
    wireMarqueeOnPage(wrap, page.page_index);
  }

  /* ---------------- Global Keyboard Shortcuts ---------------- */
  function isInputFocused() {
    const tag = (document.activeElement && document.activeElement.tagName || "").toUpperCase();
    return tag === "TEXTAREA" || tag === "INPUT" || tag === "SELECT" || Boolean(inlineEditor);
  }

  window.addEventListener("keydown", (e) => {
    const host = H();
    if (!host || !host.getJobId()) return;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && !isInputFocused()) {
      e.preventDefault();
      doHistoryStep(e.shiftKey ? "redo" : "undo");
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "y" && !isInputFocused()) {
      e.preventDefault();
      doHistoryStep("redo");
      return;
    }
    if (e.key === "Shift") {
      splitShiftHeld = true;
      if (toolMode === "split" && splitTargetBlock && splitTargetEl && splitLastClient) {
        updateSplitGuide({ clientX: splitLastClient.x, clientY: splitLastClient.y, shiftKey: true }, splitTargetBlock, splitTargetEl);
      }
    }
    if (isInputFocused()) return;

    if (e.code === "Space" && !e.repeat) {
      e.preventDefault();
      setPeekOriginal(true);
      return;
    }
    if (e.key === "Escape") {
      if (toolMode !== "select") { setToolMode("select"); return; }
      if (selectedIds.size) { clearMultiSelect(true); return; }
      return;
    }
    const low = e.key.toLowerCase();
    if (low === "v" && !e.metaKey && !e.ctrlKey) { setToolMode("select"); return; }
    if (low === "c" && !e.metaKey && !e.ctrlKey) { setToolMode(toolMode === "split" ? "select" : "split"); return; }

    if ((e.key === "Delete" || e.key === "Backspace") && !e.metaKey && !e.ctrlKey) {
      const multi = getMultiSelectedBlocks().filter(b => !b.erased);
      if (multi.length >= 2) { e.preventDefault(); eraseBlocks(multi, true); return; }
      const cur = host.getSelectedBlock();
      if (cur && !cur.erased) { e.preventDefault(); eraseBlocks([cur], true); return; }
    }

    if (selectedIds.size >= 2 && ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) {
      e.preventDefault();
      const step = e.shiftKey ? 5 : 1;
      const dx = e.key === "ArrowLeft" ? -step : e.key === "ArrowRight" ? step : 0;
      const dy = e.key === "ArrowUp" ? -step : e.key === "ArrowDown" ? step : 0;
      const blks = getMultiSelectedBlocks().filter(b => !b.locked && !b.erased);
      const irDoc = host.getIrDoc();
      const page = irDoc && irDoc.pages.find(p => p.page_index === selectedPageIdx);
      if (blks.length && page) {
        const vs = host.getViewScale();
        const patches = blks.map((b) => {
          const nb = host.clampBboxToPage([b.layout_bbox[0] + dx, b.layout_bbox[1] + dy, b.layout_bbox[2] + dx, b.layout_bbox[3] + dy], page, true);
          b.layout_bbox = nb;
          const boxEl = document.querySelector(`.dst-box[data-block-id="${CSS.escape(b.id)}"]`);
          if (boxEl) {
            boxEl.style.left = (nb[0] * vs) + "px";
            boxEl.style.top = (nb[1] * vs) + "px";
          }
          return { id: b.id, layout_bbox: nb };
        });
        updateFloatBar();
        groupNudgePending = patches;
        if (groupNudgeTimer) clearTimeout(groupNudgeTimer);
        groupNudgeTimer = setTimeout(() => {
          const payload = groupNudgePending;
          groupNudgePending = null; groupNudgeTimer = null;
          if (payload && payload.length) host.sendPatch(payload);
        }, 150);
      }
    }
  });

  window.addEventListener("keyup", (e) => {
    if (e.key === "Shift") {
      splitShiftHeld = false;
      if (toolMode === "split" && splitTargetBlock && splitTargetEl && splitLastClient) {
        updateSplitGuide({ clientX: splitLastClient.x, clientY: splitLastClient.y, shiftKey: false }, splitTargetBlock, splitTargetEl);
      }
    }
    if (e.code === "Space" && peeking) setPeekOriginal(false);
  });
  window.addEventListener("blur", () => { if (peeking) setPeekOriginal(false); });

  /* ---------------- Public Bridge API ---------------- */
  window.CanvasTools = {
    onJobLoaded(ir) {
      const dk = el("canvasDock");
      if (dk) dk.classList.add("visible");
      clearMultiSelect(false);
      setToolMode("select");
      updateHistoryUI((ir && ir.history) || { can_undo: false, can_redo: false });
      ensureFloatBar();
    },
    onJobCleared() {
      const dk = el("canvasDock");
      if (dk) dk.classList.remove("visible");
      if (groupNudgeTimer) { clearTimeout(groupNudgeTimer); groupNudgeTimer = null; groupNudgePending = null; }
      busyAction = false;
      closeInlineEditor(false);
      clearMultiSelect(false);
      hideFloatBar();
      setPeekOriginal(false);
      setToolMode("select");
      updateHistoryUI({ can_undo: false, can_redo: false });
    },
    onHistoryUpdate(meta) { updateHistoryUI(meta); },
    onPageRendered(page, wrap) {
      mountPageTools(page, wrap);
      if (selectedPageIdx === page.page_index) paintMultiSelectClasses();
      updateFloatBar();
    },
    onBlockElementCreated(page, b, db) {
      if (b.erased) db.classList.add("erased");
      if (selectedIds.has(b.id)) db.classList.add("multi-selected");
      db.addEventListener("dblclick", (ev) => {
        if (toolMode !== "select" || b.locked || b.erased) return;
        ev.stopPropagation();
        openInlineEditor(b, db);
      });
      db.addEventListener("mousemove", (ev) => {
        if (toolMode === "split") updateSplitGuide(ev, b, db);
      });
      db.addEventListener("mouseleave", () => {
        if (toolMode === "split" && splitTargetBlock && splitTargetBlock.id === b.id) clearSplitGuide();
      });
    },
    onBlockMouseDown(ev, page, b, db) {
      if (ev.button !== 0) return true;
      if (toolMode === "split") {
        ev.stopPropagation(); ev.preventDefault();
        if (!b.locked && !b.erased) {
          updateSplitGuide(ev, b, db);
          splitBlockAction(b, splitHoverAxis, splitHoverPosPt, null, false);
        }
        return true;
      }
      if (toolMode === "painter") {
        ev.stopPropagation(); ev.preventDefault();
        applyFormatPainter(b);
        return true;
      }
      if (ev.shiftKey || ev.metaKey || ev.ctrlKey) {
        ev.stopPropagation(); ev.preventDefault();
        toggleMultiBlock(page, b);
        return true;
      }
      if (selectedIds.size >= 2 && selectedIds.has(b.id)) {
        return startGroupDrag(ev, page);
      }
      if (selectedIds.size) clearMultiSelect(false);
      return false;
    },
    onSelectionChanged() { updateFloatBar(); },
    onPaneEmptyClick() {
      if (inlineEditor) closeInlineEditor(true);
      if (selectedIds.size) clearMultiSelect(true);
    },
    onDragStart() { hideFloatBar(); },
    onDragEnd() { clearSnapGuides(); updateFloatBar(); },
    isToolActive() { return toolMode !== "select" || selectedIds.size > 0 || Boolean(inlineEditor); },
    computeSnap,
    setToolMode,
    clearMultiSelect,
    doHistoryStep,
    sampleBgForBlock,
    splitAtCursor,
    eraseSelected() { const b = H().getSelectedBlock(); if (b) eraseBlocks([b], !b.erased); },
    startFormatPainter,
    setPeekOriginal,
    showToast,
  };
})();
