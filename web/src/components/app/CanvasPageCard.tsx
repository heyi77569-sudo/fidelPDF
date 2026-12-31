"use client";

import { useEffect, useRef, useState } from "react";
import { Lock, RefreshCw } from "lucide-react";
import type { BlockIR, PageIR, PageMetaItem } from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

interface CanvasPageCardProps {
  jobId: string;
  dstLang: string;
  meta: PageMetaItem;
  page?: PageIR;
  side: "left" | "right";
  scale: number;
  imageStamp: number;
  showBoxes: boolean;
  peekingOriginal: boolean;
  isTranslating: boolean;
  translatingLabel: string;
  selectedBlockId: string | null;
  lockedPaywall: boolean;
  messages: SiteMessages;
  onSelectBlock: (block: BlockIR, pageIndex: number) => void;
  onMoveResizeBlock: (blockId: string, nextBbox: number[]) => void;
  onDragFinished?: () => void;
  onUnlockPaywall: () => void;
  onRetranslatePage?: (pageIndex: number) => void;
}

export function CanvasPageCard({
  jobId,
  dstLang,
  meta,
  page,
  side,
  scale,
  imageStamp,
  showBoxes,
  peekingOriginal,
  isTranslating,
  translatingLabel,
  selectedBlockId,
  lockedPaywall,
  messages,
  onSelectBlock,
  onMoveResizeBlock,
  onDragFinished,
  onUnlockPaywall,
  onRetranslatePage,
}: CanvasPageCardProps) {
  const [dragState, setDragState] = useState<{ id: string; bbox: number[] } | null>(null);
  const [imgRetry, setImgRetry] = useState(0);
  const [loadedTranslated, setLoadedTranslated] = useState<{ key: string; url: string } | null>(null);
  const [translatedLoadFailed, setTranslatedLoadFailed] = useState<string | null>(null);
  const [inView, setInView] = useState(meta.page_index < 3);
  const cardRef = useRef<HTMLDivElement | null>(null);
  const wPx = Math.round(meta.width * scale);
  const hPx = Math.round(meta.height * scale);
  const imgScale = scale > 1.35 ? 2 : 1.5;

  const cardKey = `${jobId}::${dstLang}::${meta.page_index}`;
  const sourceBaseUrl = `/api/v1/jobs/${encodeURIComponent(jobId)}/pages/${meta.page_index}/image?variant=source&lang=${encodeURIComponent(dstLang)}&scale=${imgScale}&t=1`;
  const translatedBaseUrl = `/api/v1/jobs/${encodeURIComponent(jobId)}/pages/${meta.page_index}/image?variant=translated&lang=${encodeURIComponent(dstLang)}&scale=${imgScale}&t=${imageStamp}`;
  const activeTranslatedUrl = loadedTranslated?.key === cardKey ? loadedTranslated.url : null;
  const sourceImgUrl = imgRetry > 0 ? `${sourceBaseUrl}&r=${imgRetry}` : sourceBaseUrl;

  useEffect(() => {
    setImgRetry(0);
  }, [sourceBaseUrl]);

  useEffect(() => {
    if (inView || typeof IntersectionObserver === "undefined" || !cardRef.current) return;
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setInView(true);
          obs.disconnect();
        }
      },
      { rootMargin: "600px 0px" }
    );
    obs.observe(cardRef.current);
    return () => obs.disconnect();
  }, [inView]);

  useEffect(() => {
    if (side !== "right" || lockedPaywall || isTranslating || !inView) return;
    let cancelled = false;
    let retryTimer: number | null = null;
    let attempt = 0;

    const loadTranslated = () => {
      if (cancelled) return;
      const candidateUrl = attempt === 0 ? translatedBaseUrl : `${translatedBaseUrl}&r=${attempt}`;
      const preloader = new window.Image();
      preloader.onload = () => {
        if (cancelled) return;
        setLoadedTranslated({ key: cardKey, url: candidateUrl });
        setTranslatedLoadFailed(null);
      };
      preloader.onerror = () => {
        if (cancelled) return;
        if (attempt < 4) {
          attempt += 1;
          const delay = [350, 700, 1200, 2000][attempt - 1] ?? 1500;
          retryTimer = window.setTimeout(loadTranslated, delay);
        } else {
          setTranslatedLoadFailed(cardKey);
        }
      };
      preloader.src = candidateUrl;
    };

    loadTranslated();
    return () => {
      cancelled = true;
      if (retryTimer !== null) window.clearTimeout(retryTimer);
    };
  }, [side, lockedPaywall, isTranslating, inView, cardKey, translatedBaseUrl]);

  const awaitingFirstTranslated =
    side === "right" && !lockedPaywall && !peekingOriginal && !activeTranslatedUrl && translatedLoadFailed !== cardKey;
  const showRightShimmer = side === "right" && !lockedPaywall && (isTranslating || awaitingFirstTranslated);
  const displayImgUrl =
    side === "left" || lockedPaywall || peekingOriginal
      ? sourceImgUrl
      : activeTranslatedUrl || (translatedLoadFailed === cardKey ? sourceImgUrl : null);

  const startPointer = (e: React.PointerEvent, b: BlockIR, mode: "move" | "se") => {
    if (side !== "right" || b.locked || b.erased || e.button !== 0) return;
    e.stopPropagation();
    e.preventDefault();
    const startX = e.clientX;
    const startY = e.clientY;
    const orig = [...(b.layout_bbox || b.src_bbox)];
    let latest = orig;
    let moved = false;

    const onMove = (ev: PointerEvent) => {
      const dx = (ev.clientX - startX) / scale;
      const dy = (ev.clientY - startY) / scale;
      if (!moved && Math.hypot(ev.clientX - startX, ev.clientY - startY) < 3) return;
      moved = true;
      if (mode === "move") {
        const bw = orig[2] - orig[0];
        const bh = orig[3] - orig[1];
        const nx0 = Math.max(0, Math.min(meta.width - bw, orig[0] + dx));
        const ny0 = Math.max(0, Math.min(meta.height - bh, orig[1] + dy));
        latest = [Number(nx0.toFixed(2)), Number(ny0.toFixed(2)), Number((nx0 + bw).toFixed(2)), Number((ny0 + bh).toFixed(2))];
      } else {
        const nx1 = Math.max(orig[0] + 12, Math.min(meta.width, orig[2] + dx));
        const ny1 = Math.max(orig[1] + 10, Math.min(meta.height, orig[3] + dy));
        latest = [orig[0], orig[1], Number(nx1.toFixed(2)), Number(ny1.toFixed(2))];
      }
      setDragState({ id: b.id, bbox: latest });
    };

    const onUp = () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      setDragState(null);
      if (moved) {
        onDragFinished?.();
        onMoveResizeBlock(b.id, latest);
      }
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  };

  return (
    <div
      ref={cardRef}
      data-page-index={meta.page_index}
      className="relative mx-auto my-6 rounded-md bg-white shadow-[0_8px_28px_rgba(0,0,0,0.08),0_0_0_1px_rgba(0,0,0,0.06)]"
      style={{ width: wPx, height: hPx }}
    >
      <div className="absolute -top-6 left-0.5 flex items-center gap-2">
        <span className="rounded-full bg-[#e8e8ed] px-2 py-0.5 text-[10px] font-semibold text-[#6e6e73]">
          P{meta.page_index + 1}
        </span>
        {side === "right" && !lockedPaywall && onRetranslatePage && (
          <button
            type="button"
            onClick={() => onRetranslatePage(meta.page_index)}
            title={messages.workbench.retranslatePage}
            className="inline-flex cursor-pointer items-center gap-1 rounded-full bg-white px-2 py-0.5 text-[10px] font-medium text-[#6e6e73] shadow-xs hover:text-[#0071e3]"
          >
            <RefreshCw className="h-2.5 w-2.5" />
            {messages.workbench.retranslatePage}
          </button>
        )}
      </div>

      {displayImgUrl && (
        <img
          src={displayImgUrl}
          alt={`Page ${meta.page_index + 1}`}
          loading={meta.page_index < 3 ? "eager" : "lazy"}
          draggable={false}
          onError={() => {
            if ((side === "left" || lockedPaywall || peekingOriginal) && imgRetry < 2) {
              window.setTimeout(() => setImgRetry((n) => (n < 2 ? n + 1 : n)), 900 * (imgRetry + 1));
            }
          }}
          className={`block h-full w-full rounded-md object-contain select-none ${lockedPaywall ? "blur-md opacity-45" : ""}`}
        />
      )}

      {/* Interactive Hotspots */}
      {!lockedPaywall && page && (
        <div className="pointer-events-none absolute inset-0">
          {page.blocks.map((b) => {
            const box = dragState?.id === b.id ? dragState.bbox : (side === "left" ? b.src_bbox : b.layout_bbox || b.src_bbox);
            if (!box || box.length < 4) return null;
            const selected = selectedBlockId === b.id;
            const hasWarn = Boolean((b.warnings && b.warnings.length) || b.typeset_result?.warning);
            return (
              <div
                key={b.id}
                data-block-id={b.id}
                onClick={(e) => {
                  e.stopPropagation();
                  onSelectBlock(b, meta.page_index);
                }}
                onPointerDown={(e) => startPointer(e, b, "move")}
                style={{
                  left: box[0] * scale,
                  top: box[1] * scale,
                  width: Math.max(8, (box[2] - box[0]) * scale),
                  height: Math.max(8, (box[3] - box[1]) * scale),
                }}
                className={`pointer-events-auto absolute rounded-[3px] border transition ${
                  selected
                    ? "z-30 border-[#0071e3] bg-[#0071e3]/[0.07] ring-2 ring-[#0071e3]/25"
                    : showBoxes
                      ? hasWarn
                        ? "border-amber-500/75 hover:bg-amber-500/10"
                        : "border-dashed border-[#0071e3]/40 hover:border-[#0071e3]"
                      : "border-transparent hover:border-[#0071e3]/70 hover:bg-[#0071e3]/[0.05]"
                } ${side === "right" && !b.locked && !b.erased ? "cursor-move" : "cursor-pointer"}`}
              >
                {side === "right" && selected && !b.locked && !b.erased && (
                  <span
                    onPointerDown={(e) => startPointer(e, b, "se")}
                    className="absolute -bottom-1.5 -right-1.5 h-3 w-3 cursor-nwse-resize rounded-full border-2 border-white bg-[#0071e3] shadow"
                  />
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Per-page shimmer while translating or loading first translated PNG */}
      {showRightShimmer && (
        <div className="absolute inset-0 z-20 flex items-center justify-center rounded-md bg-white/75 backdrop-blur-[2px]">
          <span className="rounded-full border border-[#0071e3]/20 bg-white px-3.5 py-1.5 text-[12px] font-semibold text-[#0071e3] shadow">
            {translatingLabel}
          </span>
        </div>
      )}

      {/* Progressive Guest Paywall Mask for Page >= 4 */}
      {side === "right" && lockedPaywall && (
        <div className="absolute inset-0 z-20 flex flex-col items-center justify-center rounded-md bg-white/65 p-6 text-center backdrop-blur-sm">
          <div className="mb-2.5 flex h-11 w-11 items-center justify-center rounded-2xl bg-[#0071e3]/12 text-[#0071e3]">
            <Lock className="h-5 w-5" />
          </div>
          <div className="text-[16px] font-bold text-[#1d1d1f]">{messages.workbench.unlockRestTitle}</div>
          <p className="mt-1 max-w-xs text-[12.5px] text-[#6e6e73]">{messages.workbench.unlockRestSub}</p>
          <button
            type="button"
            onClick={onUnlockPaywall}
            className="mt-4 cursor-pointer rounded-full bg-[#0071e3] px-5 py-2 text-[13px] font-semibold text-white shadow hover:bg-[#0077ed]"
          >
            {messages.workbench.unlockRestBtn}
          </button>
        </div>
      )}
    </div>
  );
}
