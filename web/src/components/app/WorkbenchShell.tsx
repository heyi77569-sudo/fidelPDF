"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  Download,
  Eye,
  FileUp,
  Redo2,
  Undo2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { AppSidebar } from "@/components/app/AppSidebar";
import { AuthModal } from "@/components/app/AuthModal";
import { BlockInspector } from "@/components/app/BlockInspector";
import { CanvasPageCard } from "@/components/app/CanvasPageCard";
import {
  ApiComingSoonPanel,
  BillingPanel,
  GlossaryPanel,
  HistoryPanel,
  UsagePanel,
} from "@/components/app/ConsolePanels";
import { PipelineOverlayCard, StepperTimeline } from "@/components/app/PipelineStepperCard";
import { ReviewDrawer, ReviewGuideBar } from "@/components/app/ReviewGuideBar";
import { UnlockModal } from "@/components/app/UnlockModal";
import {
  fetchCurrentUserSession,
  getOrCreateGuestId,
  loadUserSession,
  saveUserSession,
  signOutServerSession,
  type UserSession,
} from "@/lib/authStore";
import { getConsoleCopy } from "@/lib/consoleCopy";
import type { Locale } from "@/lib/i18n";
import { consumePendingUpload } from "@/lib/pendingFileStore";
import { pollOrderUntilPaid, unlockJobPagesApi } from "@/lib/platformApi";
import {
  WORKBENCH_TARGET_LANGS,
  collectReviewItems,
  createInitialSteps,
  mapStagePayloadToStep,
} from "@/lib/workbenchHelpers";
import {
  STEP_KEYS,
  type AuthGateReason,
  type BlockIR,
  type IRDocument,
  type JobHistoryItem,
  type PageMetaItem,
  type SidebarTab,
  type SidebarTab as _ST,
  type StepItemState,
  type StepKey,
} from "@/lib/workbenchTypes";
import type { SiteMessages } from "@/messages";

void (null as unknown as _ST);

const LAST_JOB_KEY = "fidelpdf_next_last_job";

export function WorkbenchShell({ locale, messages }: { locale: Locale; messages: SiteMessages }) {
  const searchParams = useSearchParams();
  const wb = messages.workbench;
  const copy = useMemo(() => getConsoleCopy(locale), [locale]);

  const [activeTab, setActiveTab] = useState<SidebarTab>("translate");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [user, setUser] = useState<UserSession | null>(null);
  const [authModal, setAuthModal] = useState<{ open: boolean; reason: AuthGateReason }>({ open: false, reason: "signin" });
  const [unlockModalOpen, setUnlockModalOpen] = useState(false);
  const [checkoutBanner, setCheckoutBanner] = useState<string>("");
  const pendingAuthActionRef = useRef<(() => void) | null>(null);

  const [dstLang, setDstLang] = useState<string>(locale === "en" ? "zh" : locale);
  const [activeJobLang, setActiveJobLang] = useState<string>(locale === "en" ? "zh" : locale);
  const [dragOverWorkspace, setDragOverWorkspace] = useState(false);
  const [preset, setPreset] = useState("general");
  const [pagesSpec, setPagesSpec] = useState("");
  const [translateImages, setTranslateImages] = useState(false);
  const [exportMode, setExportMode] = useState<"mono" | "dual_side" | "dual_alt">("mono");
  const [showBoxes, setShowBoxes] = useState(false);
  const [zoom, setZoom] = useState(1.0);
  const [peeking, setPeeking] = useState(false);

  const [pickedFile, setPickedFile] = useState<File | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [pagesMeta, setPagesMeta] = useState<PageMetaItem[]>([]);
  const [irDoc, setIrDoc] = useState<IRDocument | null>(null);
  const [selectedBlockId, setSelectedBlockId] = useState<string | null>(null);
  const [historyJobs, setHistoryJobs] = useState<JobHistoryItem[]>([]);

  const [running, setRunning] = useState(false);
  const [busyEdit, setBusyEdit] = useState(false);
  const [fastStart, setFastStart] = useState(false);
  const [firstPageReady, setFirstPageReady] = useState(false);
  const [donePages, setDonePages] = useState<Set<number>>(new Set());
  const [steps, setSteps] = useState<Record<StepKey, StepItemState>>(() => createInitialSteps(false, false));
  const [popoverOpen, setPopoverOpen] = useState(false);
  const [statusText, setStatusText] = useState(wb.statusIdle);
  const [statusTone, setStatusTone] = useState<"idle" | "live" | "done" | "err">("idle");
  const [imgStamps, setImgStamps] = useState<Record<number, number>>({});

  const [reviewDrawerOpen, setReviewDrawerOpen] = useState(false);
  const [reviewBarVisible, setReviewBarVisible] = useState(false);
  const [reviewCursor, setReviewCursor] = useState(0);
  const [reviewedIds, setReviewedIds] = useState<Set<string>>(new Set());

  const fileInputRef = useRef<HTMLInputElement>(null);
  const esRef = useRef<EventSource | null>(null);
  const leftBodyRef = useRef<HTMLDivElement>(null);
  const rightBodyRef = useRef<HTMLDivElement>(null);
  const syncLockRef = useRef<string | null>(null);
  const pendingReadyPagesRef = useRef<Map<number, IRDocument["pages"][number]>>(new Map());
  const suppressPaneClickRef = useRef(false);
  const autoStartOnPickRef = useRef(false);

  const computeFitZoom = useCallback((metas: PageMetaItem[]) => {
    if (!metas.length) return;
    const maxW = Math.max(...metas.map((m) => m.width || 595), 300);
    const applyFit = () => {
      const measured = rightBodyRef.current?.clientWidth || leftBodyRef.current?.clientWidth || 0;
      const fallback = typeof window !== "undefined" ? Math.max(300, Math.floor((window.innerWidth - 72) / 2)) : 560;
      const paneW = measured > 120 ? measured : fallback;
      const fit = Math.max(0.45, Math.min(1.15, Number(((paneW - 44) / maxW).toFixed(2))));
      setZoom(fit);
    };
    applyFit();
    if (typeof window !== "undefined") {
      window.setTimeout(applyFit, 240);
    }
  }, []);

  const rememberLastJob = useCallback((id: string | null, lang: string) => {
    try {
      if (!id) localStorage.removeItem(LAST_JOB_KEY);
      else localStorage.setItem(LAST_JOB_KEY, JSON.stringify({ jobId: id, dstLang: lang }));
    } catch {
      // ignore storage quota errors
    }
  }, []);

  const selectedBlock = useMemo<BlockIR | null>(() => {
    if (!irDoc || !selectedBlockId) return null;
    for (const p of irDoc.pages) {
      const f = p.blocks.find((b) => b.id === selectedBlockId);
      if (f) return f;
    }
    return null;
  }, [irDoc, selectedBlockId]);

  const reviewItems = useMemo(() => collectReviewItems(irDoc, reviewedIds, messages), [irDoc, reviewedIds, messages]);

  const refreshHistory = useCallback(async () => {
    try {
      const res = await fetch("/api/v1/jobs");
      if (!res.ok) return;
      const data = await res.json();
      setHistoryJobs(Array.isArray(data.jobs) ? data.jobs : []);
    } catch {
      // ignore offline
    }
  }, []);

  const bumpPageStamp = useCallback((pIdx: number) => {
    setImgStamps((prev) => ({ ...prev, [pIdx]: Date.now() }));
  }, []);

  const subscribeEvents = useCallback(
    (targetJobId: string, targetLang: string, totalPages: number) => {
      if (esRef.current) {
        esRef.current.close();
        esRef.current = null;
      }
      const es = new EventSource(
        `/api/v1/jobs/${encodeURIComponent(targetJobId)}/events?lang=${encodeURIComponent(targetLang)}`
      );
      esRef.current = es;

      es.addEventListener("stage_changed", (ev) => {
        const payload = JSON.parse((ev as MessageEvent).data) as Record<string, unknown>;
        const step = mapStagePayloadToStep(payload);
        if (!step) return;
        const st = (typeof payload.status === "string" ? payload.status : "active") as StepItemState["status"];
        const done = typeof payload.done === "number" ? payload.done : undefined;
        const total = typeof payload.total === "number" ? payload.total : undefined;
        const meta = done !== undefined && total ? `${done}/${total}` : "";
        setSteps((prev) => {
          const next = { ...prev };
          if (typeof payload.fast_start === "boolean" && payload.fast_start) {
            if (next.parse_rest.status === "skipped") next.parse_rest = { status: "pending", meta: "" };
            if (next.ocr_rest.status === "skipped") next.ocr_rest = { status: "pending", meta: "" };
          }
          next[step] = { status: st, meta: meta || next[step]?.meta || "" };
          if (step === "ai_translate" && next.pre_analyze.status === "active") {
            next.pre_analyze = { status: "done", meta: next.pre_analyze.meta };
          }
          return next;
        });
        setStatusText(`${wb.steps[step] || step}${meta ? ` (${meta})` : ""}`);
        setStatusTone("live");
      });

      es.addEventListener("page_ready", (ev) => {
        const d = JSON.parse((ev as MessageEvent).data) as { page_index: number; page?: IRDocument["pages"][number] };
        setFirstPageReady(true);
        setDonePages((prev) => {
          const next = new Set(prev);
          next.add(d.page_index);
          setSteps((sPrev) => ({
            ...sPrev,
            ai_translate: {
              status: next.size >= totalPages ? "done" : "active",
              meta: `${next.size}/${totalPages}`,
            },
          }));
          return next;
        });
        if (d.page) {
          pendingReadyPagesRef.current.set(d.page_index, d.page);
          setIrDoc((prev) => {
            if (!prev) return prev;
            const pages = [...prev.pages];
            const idx = pages.findIndex((p) => p.page_index === d.page_index);
            if (idx >= 0) pages[idx] = d.page!;
            return { ...prev, pages };
          });
        }
        bumpPageStamp(d.page_index);
      });

      es.addEventListener("job_completed", async () => {
        es.close();
        esRef.current = null;
        pendingReadyPagesRef.current.clear();
        setRunning(false);
        setFirstPageReady(true);
        setPopoverOpen(false);
        setSteps((prev) => {
          const next = { ...prev };
          for (const k of STEP_KEYS) {
            if (next[k].status !== "skipped") next[k] = { ...next[k], status: "done" };
          }
          return next;
        });
        try {
          const r = await fetch(`/api/v1/jobs/${encodeURIComponent(targetJobId)}/ir?lang=${encodeURIComponent(targetLang)}`);
          if (r.ok) {
            const full = (await r.json()) as IRDocument;
            setIrDoc(full);
            setDonePages(new Set(full.pages.map((p) => p.page_index)));
            const now = Date.now();
            const stamps: Record<number, number> = {};
            full.pages.forEach((p) => { stamps[p.page_index] = now; });
            setImgStamps(stamps);
          }
        } catch {
          // ignore
        }
        rememberLastJob(targetJobId, targetLang);
        setReviewBarVisible(true);
        setStatusText(copy.translationComplete);
        setStatusTone("done");
        refreshHistory();
      });

      es.addEventListener("error", (ev) => {
        const msg = (ev as MessageEvent).data;
        if (!msg) return;
        es.close();
        esRef.current = null;
        setRunning(false);
        setStatusText(`Error: ${msg}`);
        setStatusTone("err");
      });
    },
    [bumpPageStamp, copy.translationComplete, refreshHistory, rememberLastJob, wb.steps]
  );

  const startJob = useCallback(
    async (file: File, opts?: { dstLang?: string; preset?: string; translateImages?: boolean }) => {
      const useLang = opts?.dstLang || dstLang;
      const usePreset = opts?.preset || preset;
      const useImg = opts?.translateImages ?? translateImages;

      if (esRef.current) {
        esRef.current.close();
        esRef.current = null;
      }
      pendingReadyPagesRef.current.clear();
      setPickedFile(file);
      setJobId(null);
      setIrDoc(null);
      setPagesMeta([]);
      setDstLang(useLang);
      setActiveJobLang(useLang);
      setActiveTab("translate");
      setSidebarCollapsed(true);
      setSelectedBlockId(null);
      setReviewedIds(new Set());
      setReviewBarVisible(false);
      setRunning(true);
      setFirstPageReady(false);
      setDonePages(new Set());
      setSteps(createInitialSteps(false, false));
      setStatusText(copy.uploadingPdf);
      setStatusTone("live");

      const fd = new FormData();
      fd.append("file", file);
      fd.append("dst_lang", useLang);
      fd.append("preset", usePreset);
      if (pagesSpec.trim()) fd.append("pages", pagesSpec.trim());
      fd.append("translate_images", useImg ? "true" : "false");
      fd.append("async_parse", "true");
      fd.append("fast_first_pages", "3");

      try {
        const res = await fetch("/api/v1/jobs", { method: "POST", body: fd });
        const data = await res.json();
        if (!res.ok) {
          setRunning(false);
          setStatusText(data.message || data.detail || `HTTP ${res.status}`);
          setStatusTone("err");
          return;
        }
        const metas: PageMetaItem[] = data.pages_meta || [];
        setJobId(data.job_id);
        setPagesMeta(metas);
        setFastStart(Boolean(data.fast_start));
        setSteps(createInitialSteps(Boolean(data.fast_start), Boolean(data.reused_base)));
        computeFitZoom(metas);
        rememberLastJob(data.job_id, useLang);
        const initStamps: Record<number, number> = {};
        const now = Date.now();
        metas.forEach((m) => { initStamps[m.page_index] = now; });
        setImgStamps(initStamps);
        subscribeEvents(data.job_id, useLang, data.page_count || 1);

        const irRes = await fetch(`/api/v1/jobs/${encodeURIComponent(data.job_id)}/ir?lang=${encodeURIComponent(useLang)}`);
        if (irRes.ok) {
          const initIr = (await irRes.json()) as IRDocument;
          if (pendingReadyPagesRef.current.size > 0) {
            initIr.pages = initIr.pages.map((p) => pendingReadyPagesRef.current.get(p.page_index) ?? p);
          }
          setIrDoc((cur) => cur || initIr);
        }
      } catch (err) {
        setRunning(false);
        setStatusText(String(err));
        setStatusTone("err");
      }
    },
    [computeFitZoom, copy.uploadingPdf, dstLang, pagesSpec, preset, rememberLastJob, subscribeEvents, translateImages]
  );

  const openJob = useCallback(
    async (targetId: string, lang: string) => {
      if (esRef.current) {
        esRef.current.close();
        esRef.current = null;
      }
      pendingReadyPagesRef.current.clear();
      setActiveTab("translate");
      setSidebarCollapsed(true);
      setSelectedBlockId(null);
      setRunning(false);
      setFirstPageReady(true);
      const res = await fetch(`/api/v1/jobs/${encodeURIComponent(targetId)}/ir?lang=${encodeURIComponent(lang)}`);
      if (!res.ok) {
        setStatusText(copy.loadJobFailed(targetId));
        setStatusTone("err");
        return;
      }
      const ir = (await res.json()) as IRDocument;
      setJobId(targetId);
      setDstLang(lang);
      setActiveJobLang(lang);
      setIrDoc(ir);
      const metas: PageMetaItem[] = ir.pages.map((p) => ({
        page_index: p.page_index,
        width: p.width,
        height: p.height,
        page_type: p.preflight?.page_type,
      }));
      setPagesMeta(metas);
      computeFitZoom(metas);
      rememberLastJob(targetId, lang);
      setDonePages(new Set(metas.map((m) => m.page_index)));
      const now = Date.now();
      const stamps: Record<number, number> = {};
      metas.forEach((m) => { stamps[m.page_index] = now; });
      setImgStamps(stamps);
      setReviewBarVisible(true);
      setStatusText(copy.loadedJob(targetId, metas.length));
      setStatusTone("done");
    },
    [computeFitZoom, copy, rememberLastJob]
  );

  const deleteJob = useCallback(
    async (targetId: string) => {
      await fetch(`/api/v1/jobs/${encodeURIComponent(targetId)}`, { method: "DELETE" });
      if (targetId === jobId) {
        setJobId(null);
        setIrDoc(null);
        setPagesMeta([]);
        setSelectedBlockId(null);
        rememberLastJob(null, dstLang);
      }
      refreshHistory();
    },
    [dstLang, jobId, refreshHistory, rememberLastJob]
  );

  const applyUpdatedPages = useCallback(
    (data: { ir_revision?: number; updated_pages?: IRDocument["pages"]; page?: IRDocument["pages"][number]; history?: IRDocument["history"] }) => {
      const ups = data.updated_pages || (data.page ? [data.page] : []);
      setIrDoc((prev) => {
        if (!prev) return prev;
        const pages = [...prev.pages];
        for (const up of ups) {
          const idx = pages.findIndex((p) => p.page_index === up.page_index);
          if (idx >= 0) pages[idx] = up;
        }
        return {
          ...prev,
          ir_revision: typeof data.ir_revision === "number" ? data.ir_revision : prev.ir_revision,
          history: data.history ?? prev.history,
          pages,
        };
      });
      for (const up of ups) bumpPageStamp(up.page_index);
    },
    [bumpPageStamp]
  );

  const patchBlock = useCallback(
    async (blockId: string, patch: Record<string, unknown>) => {
      if (!jobId || !irDoc) return;
      setBusyEdit(true);
      try {
        let res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/ir?lang=${encodeURIComponent(activeJobLang)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ir_revision: irDoc.ir_revision, blocks: [{ id: blockId, ...patch }] }),
        });
        if (res.status === 409) {
          const latest = await (await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/ir?lang=${encodeURIComponent(activeJobLang)}`)).json();
          res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/ir?lang=${encodeURIComponent(activeJobLang)}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ir_revision: latest.ir_revision, blocks: [{ id: blockId, ...patch }] }),
          });
        }
        if (res.ok) applyUpdatedPages(await res.json());
      } finally {
        setBusyEdit(false);
      }
    },
    [activeJobLang, applyUpdatedPages, irDoc, jobId]
  );

  const retranslateBlock = useCallback(
    async (blockId: string, instruction: string) => {
      if (!jobId) return;
      setBusyEdit(true);
      try {
        const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/blocks/${encodeURIComponent(blockId)}/retranslate`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ lang: activeJobLang, instruction }),
        });
        if (res.ok) {
          const d = await res.json();
          setIrDoc((prev) => {
            if (!prev || !d.block) return prev;
            const pages = prev.pages.map((p) => ({
              ...p,
              blocks: p.blocks.map((b) => (b.id === d.block.id ? d.block : b)),
            }));
            return { ...prev, ir_revision: d.ir_revision ?? prev.ir_revision, pages };
          });
          if (typeof d.page_index === "number") bumpPageStamp(d.page_index);
        }
      } finally {
        setBusyEdit(false);
      }
    },
    [activeJobLang, bumpPageStamp, jobId]
  );

  const retranslatePage = useCallback(
    async (pageIndex: number) => {
      if (!jobId) return;
      setBusyEdit(true);
      setStatusText(copy.retranslatingPage(pageIndex + 1));
      setStatusTone("live");
      try {
        const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/pages/${pageIndex}/retranslate`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ lang: activeJobLang, instruction: "" }),
        });
        if (res.ok) {
          applyUpdatedPages(await res.json());
          setStatusText(copy.retranslatedPage(pageIndex + 1));
          setStatusTone("done");
        }
      } finally {
        setBusyEdit(false);
      }
    },
    [activeJobLang, applyUpdatedPages, copy, jobId]
  );

  const sampleBg = useCallback(
    async (blockId: string) => {
      if (!jobId) return;
      setBusyEdit(true);
      try {
        const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/blocks/${encodeURIComponent(blockId)}/sample-bg`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ lang: activeJobLang, apply: true }),
        });
        if (res.ok) applyUpdatedPages(await res.json());
      } finally {
        setBusyEdit(false);
      }
    },
    [activeJobLang, applyUpdatedPages, jobId]
  );

  const doHistoryStep = useCallback(
    async (dir: "undo" | "redo") => {
      if (!jobId) return;
      setBusyEdit(true);
      try {
        const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/history/${dir}?lang=${encodeURIComponent(activeJobLang)}`, {
          method: "POST",
        });
        if (res.ok) applyUpdatedPages(await res.json());
      } finally {
        setBusyEdit(false);
      }
    },
    [activeJobLang, applyUpdatedPages, jobId]
  );

  const runExportNow = useCallback(async () => {
    if (!jobId) return;
    setStatusText(copy.exportingPdf);
    setStatusTone("live");
    const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang: activeJobLang, mode: exportMode }),
    });
    if (!res.ok) {
      if (res.status === 402) {
        setStatusText(locale === "zh" ? "请先解锁页面后再导出无水印 PDF" : "Unlock pages before exporting watermark-free PDF");
        setStatusTone("idle");
        setUnlockModalOpen(true);
        return;
      }
      setStatusText(copy.exportFailed);
      setStatusTone("err");
      return;
    }
    const data = await res.json();
    if (data.download_url) {
      const a = document.createElement("a");
      a.href = data.download_url;
      a.download = data.filename || `fidelpdf_${activeJobLang}.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
    }
    setStatusText(copy.exportedPdf(data.filename || "PDF"));
    setStatusTone("done");
  }, [activeJobLang, copy, exportMode, jobId]);

  const requestExport = useCallback(() => {
    if (!user) {
      pendingAuthActionRef.current = () => {
        void runExportNow();
      };
      setAuthModal({ open: true, reason: "export" });
      return;
    }
    void runExportNow();
  }, [runExportNow, user]);

  const switchLanguageReuseBase = useCallback(
    async (overrideLang?: string) => {
      if (!jobId) return;
      const targetLang = overrideLang || dstLang;
      if (esRef.current) {
        esRef.current.close();
        esRef.current = null;
      }
      pendingReadyPagesRef.current.clear();
      setDstLang(targetLang);
      setActiveJobLang(targetLang);
      setSelectedBlockId(null);
      setRunning(true);
      setFirstPageReady(false);
      setDonePages(new Set());
      setSteps(createInitialSteps(false, true));
      const res = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/translate`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dst_lang: targetLang }),
      });
      const data = await res.json();
      if (!res.ok) {
        setRunning(false);
        setStatusText(data.detail || copy.switchLangFailed);
        setStatusTone("err");
        return;
      }
      if (data.cached) {
        await openJob(jobId, targetLang);
        return;
      }
      rememberLastJob(jobId, targetLang);
      subscribeEvents(jobId, targetLang, data.page_count || pagesMeta.length || 1);
      const irRes = await fetch(`/api/v1/jobs/${encodeURIComponent(jobId)}/ir?lang=${encodeURIComponent(targetLang)}`);
      if (irRes.ok) {
        const initIr = (await irRes.json()) as IRDocument;
        if (pendingReadyPagesRef.current.size > 0) {
          initIr.pages = initIr.pages.map((p) => pendingReadyPagesRef.current.get(p.page_index) ?? p);
        }
        setIrDoc(initIr);
      }
    },
    [copy.switchLangFailed, dstLang, jobId, openJob, pagesMeta.length, rememberLastJob, subscribeEvents]
  );

  useEffect(() => {
    getOrCreateGuestId();
    setUser(loadUserSession());
    void fetchCurrentUserSession().then((live) => {
      if (live) setUser(live);
    });
    void refreshHistory();

    const qCheckout = searchParams.get("checkout");
    const qOrderId = searchParams.get("order_id");
    const qRefJob = searchParams.get("job");
    const qRefPages = searchParams.get("pages") || undefined;
    if (qCheckout === "success" && qOrderId) {
      setCheckoutBanner(locale === "zh" ? "正在确认支付入账（最多轮询 30 秒）…" : "Confirming payment (polling up to 30s)…");
      void pollOrderUntilPaid(qOrderId).then(async ({ paid, order }) => {
        if (!paid || !order) {
          setCheckoutBanner(locale === "zh" ? "支付确认超时，请在「充值与账单」刷新余额或联系客服。" : "Payment confirmation timed out. Refresh Billing to check your credits.");
          return;
        }
        setUser((prev) => {
          if (!prev) return prev;
          const next = { ...prev, credits: order.credits_balance, plan: "pro" as const };
          saveUserSession(next);
          return next;
        });
        if (qRefJob) {
          try {
            const unlockRes = await unlockJobPagesApi(qRefJob, qRefPages);
            setUser((prev) => {
              if (!prev) return prev;
              const next = { ...prev, credits: unlockRes.balance_after };
              saveUserSession(next);
              return next;
            });
            setCheckoutBanner(locale === "zh" ? `点数已到账并自动扣减 ${unlockRes.charged_credits} 点，正在续跑全文翻译！` : `Credits received! Auto-unlocked ${unlockRes.unlocked_pages.length} page(s) and resuming translation.`);
            void openJob(qRefJob, activeJobLang);
            return;
          } catch {
            // fall through to success banner
          }
        }
        setCheckoutBanner(locale === "zh" ? `充值成功！当前可用余额 ${order.credits_balance} 点。` : `Payment confirmed! Available balance: ${order.credits_balance} pts.`);
      });
    }

    const qLang = searchParams.get("dst_lang");
    const qPreset = searchParams.get("preset");
    const qImg = searchParams.get("translate_images");
    const qSignIn = searchParams.get("signin");
    if (qLang) {
      setDstLang(qLang);
      setActiveJobLang(qLang);
    }
    if (qPreset) setPreset(qPreset);
    if (qImg === "1" || qImg === "true") setTranslateImages(true);
    if (qSignIn === "1" && !loadUserSession()) setAuthModal({ open: true, reason: "signin" });

    const pending = consumePendingUpload();
    if (pending) {
      setDstLang(pending.dstLang);
      setActiveJobLang(pending.dstLang);
      setPreset(pending.preset);
      setTranslateImages(pending.translateImages);
      void startJob(pending.file, pending);
    } else {
      try {
        const saved = localStorage.getItem(LAST_JOB_KEY);
        if (saved) {
          const parsed = JSON.parse(saved) as { jobId?: string; dstLang?: string };
          if (parsed.jobId && parsed.dstLang) {
            void openJob(parsed.jobId, parsed.dstLang);
          }
        }
      } catch {
        // ignore invalid storage
      }
    }
    return () => {
      if (esRef.current) esRef.current.close();
    };
    // Run once on initial mount for URL presets, pending upload handoff, and F5 restore.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) {
          if (irDoc?.history?.can_redo && !busyEdit) void doHistoryStep("redo");
        } else {
          if (irDoc?.history?.can_undo && !busyEdit) void doHistoryStep("undo");
        }
        return;
      }
      if (e.ctrlKey && e.key.toLowerCase() === "y") {
        e.preventDefault();
        if (irDoc?.history?.can_redo && !busyEdit) void doHistoryStep("redo");
        return;
      }
      if (selectedBlock && !selectedBlock.locked && !selectedBlock.erased && !busyEdit && ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) {
        e.preventDefault();
        const step = e.shiftKey ? 5 : 1;
        const dx = e.key === "ArrowLeft" ? -step : e.key === "ArrowRight" ? step : 0;
        const dy = e.key === "ArrowUp" ? -step : e.key === "ArrowDown" ? step : 0;
        const cur = selectedBlock.layout_bbox || selectedBlock.src_bbox;
        const nextBox = [
          Number(Math.max(0, cur[0] + dx).toFixed(2)),
          Number(Math.max(0, cur[1] + dy).toFixed(2)),
          Number(Math.max(cur[0] + dx + 8, cur[2] + dx).toFixed(2)),
          Number(Math.max(cur[1] + dy + 8, cur[3] + dy).toFixed(2)),
        ];
        void patchBlock(selectedBlock.id, { layout_bbox: nextBox });
        return;
      }
      if (e.code === "Space") {
        e.preventDefault();
        setPeeking(true);
      } else if (e.key === "Escape") {
        setSelectedBlockId(null);
        setPopoverOpen(false);
      }
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === "Space") setPeeking(false);
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, [busyEdit, doHistoryStep, irDoc?.history?.can_redo, irDoc?.history?.can_undo, patchBlock, selectedBlock]);

  const syncScroll = (source: "left" | "right") => {
    if (syncLockRef.current && syncLockRef.current !== source) return;
    const from = source === "left" ? leftBodyRef.current : rightBodyRef.current;
    const to = source === "left" ? rightBodyRef.current : leftBodyRef.current;
    if (!from || !to) return;
    syncLockRef.current = source;
    const maxFrom = Math.max(1, from.scrollHeight - from.clientHeight);
    const maxTo = Math.max(1, to.scrollHeight - to.clientHeight);
    to.scrollTop = (from.scrollTop / maxFrom) * maxTo;
    requestAnimationFrame(() => {
      syncLockRef.current = null;
    });
  };

  const focusBlock = (block: BlockIR, _pageIndex: number) => {
    setSelectedBlockId(block.id);
    requestAnimationFrame(() => {
      const el = rightBodyRef.current?.querySelector(`[data-block-id="${CSS.escape(block.id)}"]`);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  };

  const pendingReviewCount = reviewItems.filter((x) => !x.checked).length;

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[#f5f5f7] text-[#1d1d1f]">
      <AppSidebar
        locale={locale}
        messages={messages}
        activeTab={activeTab}
        onSelectTab={(tab) => {
          setActiveTab(tab);
          if (tab === "history" || tab === "usage") void refreshHistory();
        }}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        user={user}
        onOpenAuth={() => setAuthModal({ open: true, reason: "signin" })}
        onSignOut={() => {
          void signOutServerSession();
          setUser(null);
        }}
        historyCount={historyJobs.length}
      />

      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {activeTab === "history" && (
          <div className="flex-1 overflow-y-auto">
            <HistoryPanel
              locale={locale}
              jobs={historyJobs}
              activeJobId={jobId}
              messages={messages}
              onRefresh={refreshHistory}
              onOpenJob={openJob}
              onDeleteJob={deleteJob}
            />
          </div>
        )}
        {activeTab === "glossary" && (
          <div className="flex-1 overflow-y-auto">
            <GlossaryPanel locale={locale} jobId={jobId} dstLang={activeJobLang} messages={messages} />
          </div>
        )}
        {activeTab === "billing" && (
          <div className="flex-1 overflow-y-auto">
            <BillingPanel
              locale={locale}
              user={user}
              onOpenAuth={() => setAuthModal({ open: true, reason: "signin" })}
              onBalanceSynced={(credits) =>
                setUser((prev) => {
                  if (!prev) return prev;
                  const next = { ...prev, credits };
                  saveUserSession(next);
                  return next;
                })
              }
            />
          </div>
        )}
        {activeTab === "usage" && (
          <div className="flex-1 overflow-y-auto">
            <UsagePanel locale={locale} jobs={historyJobs} />
          </div>
        )}
        {activeTab === "api" && (
          <div className="flex-1 overflow-y-auto">
            <ApiComingSoonPanel locale={locale} />
          </div>
        )}

        {activeTab === "translate" && (
          <>
            {/* Top Workbench Controls */}
            <header className="flex-none border-b border-black/[0.08] bg-white/85 backdrop-blur-xl">
              <div className="flex flex-wrap items-center gap-2 px-4 py-2">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf,application/pdf"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    e.target.value = "";
                    if (!f) return;
                    setPickedFile(f);
                    if (autoStartOnPickRef.current) {
                      autoStartOnPickRef.current = false;
                      void startJob(f);
                    }
                  }}
                />
                <button
                  type="button"
                  onClick={() => {
                    autoStartOnPickRef.current = true;
                    fileInputRef.current?.click();
                  }}
                  className="inline-flex h-8 max-w-[180px] cursor-pointer items-center gap-1.5 rounded-full border border-black/12 bg-[#f5f5f7] px-3 text-[12px] font-medium hover:border-[#0071e3]"
                >
                  <FileUp className="h-3.5 w-3.5 shrink-0 text-[#0071e3]" />
                  <span className="truncate">{pickedFile ? pickedFile.name : wb.choosePdf}</span>
                </button>

                <select
                  value={dstLang}
                  onChange={(e) => setDstLang(e.target.value)}
                  className="h-8 rounded-full border border-black/12 bg-white px-2.5 text-[12px] font-medium"
                >
                  {WORKBENCH_TARGET_LANGS.map(([code, name]) => (
                    <option key={code} value={code}>
                      {name}
                    </option>
                  ))}
                </select>

                <select
                  value={preset}
                  onChange={(e) => setPreset(e.target.value)}
                  className="h-8 rounded-full border border-black/12 bg-white px-2.5 text-[12px] font-medium"
                >
                  {Object.entries(messages.presets).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>

                <input
                  value={pagesSpec}
                  onChange={(e) => setPagesSpec(e.target.value)}
                  placeholder={wb.pagesPlaceholder}
                  className="h-8 w-24 rounded-full border border-black/12 bg-white px-2.5 text-[12px]"
                />

                <button
                  type="button"
                  disabled={!pickedFile || running}
                  onClick={() => pickedFile && void startJob(pickedFile)}
                  className="h-8 cursor-pointer rounded-full bg-[#0071e3] px-3.5 text-[12px] font-semibold text-white transition hover:bg-[#0077ed] disabled:opacity-45"
                >
                  {wb.startBtn}
                </button>

                {jobId && !running && (
                  <button
                    type="button"
                    onClick={() => void switchLanguageReuseBase()}
                    className="h-8 cursor-pointer rounded-full border border-black/12 bg-white px-3 text-[12px] font-medium hover:bg-[#f5f5f7]"
                  >
                    {wb.switchLangBtn}
                  </button>
                )}

                <div className="ml-auto flex flex-wrap items-center gap-1.5">
                  <div className="inline-flex items-center rounded-full border border-black/10 bg-[#f5f5f7] p-0.5">
                    <button
                      type="button"
                      onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.15).toFixed(2))))}
                      className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-full hover:bg-white"
                    >
                      <ZoomOut className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={() => computeFitZoom(pagesMeta)}
                      title={copy.fitZoom}
                      className="cursor-pointer rounded-full px-1.5 text-[11px] font-semibold tabular-nums hover:bg-white"
                    >
                      {Math.round(zoom * 100)}%
                    </button>
                    <button
                      type="button"
                      onClick={() => setZoom((z) => Math.min(2.0, Number((z + 0.15).toFixed(2))))}
                      className="flex h-6 w-6 cursor-pointer items-center justify-center rounded-full hover:bg-white"
                    >
                      <ZoomIn className="h-3.5 w-3.5" />
                    </button>
                  </div>

                  {reviewItems.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setReviewDrawerOpen(true)}
                      className="h-8 cursor-pointer rounded-full border border-amber-500/35 bg-amber-50 px-3 text-[12px] font-semibold text-amber-800 hover:bg-amber-100"
                    >
                      {wb.reviewPrefix}
                      {pendingReviewCount}
                    </button>
                  )}

                  <select
                    value={exportMode}
                    onChange={(e) => setExportMode(e.target.value as "mono" | "dual_side" | "dual_alt")}
                    className="h-8 rounded-full border border-black/12 bg-white px-2.5 text-[12px]"
                  >
                    <option value="mono">{wb.exportModes.mono}</option>
                    <option value="dual_side">{wb.exportModes.dual_side}</option>
                    <option value="dual_alt">{wb.exportModes.dual_alt}</option>
                  </select>

                  <button
                    type="button"
                    disabled={!jobId || running}
                    onClick={requestExport}
                    className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-full bg-[#1d1d1f] px-3.5 text-[12px] font-semibold text-white hover:bg-black disabled:opacity-40"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {wb.exportPdf}
                  </button>
                </div>
              </div>

              {/* Status Strip + Toggles */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-black/[0.06] bg-[#fafafa]/90 px-4 py-1 text-[11.5px] text-[#6e6e73]">
                <div className="flex items-center gap-2">
                  <span
                    className={`h-2 w-2 rounded-full ${
                      statusTone === "live"
                        ? "animate-pulse bg-[#0071e3]"
                        : statusTone === "done"
                          ? "bg-[#28cd41]"
                          : statusTone === "err"
                            ? "bg-red-500"
                            : "bg-[#c7c7cc]"
                    }`}
                  />
                  <span className={statusTone === "err" ? "font-semibold text-red-600" : ""}>{statusText}</span>
                  {!user && <span className="hidden rounded-full bg-[#0071e3]/10 px-2 py-0.5 text-[10.5px] font-semibold text-[#0071e3] xl:inline">{wb.guestFreeBanner}</span>}
                </div>
                <div className="flex items-center gap-3">
                  <label className="inline-flex cursor-pointer items-center gap-1">
                    <input type="checkbox" checked={showBoxes} onChange={(e) => setShowBoxes(e.target.checked)} className="accent-[#0071e3]" />
                    {wb.showBoxes}
                  </label>
                  <label className="inline-flex cursor-pointer items-center gap-1">
                    <input type="checkbox" checked={translateImages} onChange={(e) => setTranslateImages(e.target.checked)} className="accent-[#0071e3]" />
                    {wb.translateImages}
                  </label>
                </div>
              </div>
            </header>

            {(() => {
              const srcBase = (irDoc?.doc_meta?.source_lang || "").split("-")[0].toLowerCase();
              const tgtLower = activeJobLang.toLowerCase();
              const tgtBase = tgtLower.split("-")[0];
              const isSameLang =
                Boolean(jobId && !running && srcBase && srcBase !== "auto" && srcBase === tgtBase && tgtLower !== "zh-tw");
              if (!isSameLang) return null;
              const altCode = tgtBase === "zh" ? "en" : "zh";
              const altLabel = WORKBENCH_TARGET_LANGS.find(([c]) => c === altCode)?.[1] || altCode.toUpperCase();
              return (
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-500/25 bg-amber-50/90 px-4 py-1.5 text-[12px] text-amber-950">
                  <span>{copy.sameLangBanner(activeJobLang)}</span>
                  <button
                    type="button"
                    onClick={() => void switchLanguageReuseBase(altCode)}
                    className="cursor-pointer rounded-full bg-[#0071e3] px-3 py-0.5 text-[11.5px] font-semibold text-white hover:bg-[#0077ed]"
                  >
                    {copy.quickSwitchBtn(altLabel)}
                  </button>
                </div>
              );
            })()}

            {checkoutBanner && (
              <div data-testid="checkout-status-banner" className="flex items-center justify-between gap-2 border-b border-[#0fb978]/30 bg-[#0fb978]/10 px-4 py-2 text-[12.5px] font-semibold text-[#166534]">
                <span>{checkoutBanner}</span>
                <button type="button" onClick={() => setCheckoutBanner("")} className="cursor-pointer text-[11.5px] underline">
                  {locale === "zh" ? "关闭" : "Dismiss"}
                </button>
              </div>
            )}

            {/* Dual-Pane Live Canvas */}
            <main
              onDragOver={(e) => {
                if (e.dataTransfer.types.includes("Files")) {
                  e.preventDefault();
                  setDragOverWorkspace(true);
                }
              }}
              onDragLeave={(e) => {
                if (e.currentTarget.contains(e.relatedTarget as Node | null)) return;
                setDragOverWorkspace(false);
              }}
              onDrop={(e) => {
                e.preventDefault();
                setDragOverWorkspace(false);
                const f = e.dataTransfer.files?.[0];
                if (f && f.name.toLowerCase().endsWith(".pdf")) void startJob(f);
              }}
              className="relative grid min-h-0 flex-1 grid-cols-1 grid-rows-2 divide-y divide-black/[0.08] md:grid-cols-2 md:grid-rows-1 md:divide-x md:divide-y-0"
            >
              {dragOverWorkspace && (
                <div className="pointer-events-none absolute inset-3 z-50 flex items-center justify-center rounded-2xl border-2 border-dashed border-[#0071e3] bg-white/90 text-[16px] font-bold text-[#0071e3] shadow-xl backdrop-blur-md">
                  {copy.dropAnywhere}
                </div>
              )}
              {/* Left: Original PDF */}
              <section className="flex min-h-0 min-w-0 flex-col">
                <div className="flex h-8 flex-none items-center gap-2 border-b border-black/[0.06] bg-white/75 px-4 text-[11.5px] font-semibold text-[#6e6e73]">
                  <span className="h-2 w-2 rounded-full bg-[#86868b]" />
                  {wb.originalPane}
                </div>
                <div
                  ref={leftBodyRef}
                  onScroll={() => syncScroll("left")}
                  onClick={() => setSelectedBlockId(null)}
                  className="flex-1 overflow-auto px-4 pb-16 pt-2"
                >
                  {!jobId ? (
                    <div
                      onDragOver={(e) => e.preventDefault()}
                      onDrop={(e) => {
                        e.preventDefault();
                        const f = e.dataTransfer.files?.[0];
                        if (f && f.name.toLowerCase().endsWith(".pdf")) void startJob(f);
                      }}
                      className="flex h-full min-h-[260px] flex-col items-center justify-center rounded-2xl border-2 border-dashed border-black/10 bg-white/70 p-8 text-center"
                    >
                      <FileUp className="mb-3 h-8 w-8 text-[#0071e3]" />
                      <div className="text-[16px] font-bold text-[#1d1d1f]">{wb.dropTitle}</div>
                      <p className="mt-1 max-w-sm text-[12.5px] text-[#6e6e73]">{wb.dropSub}</p>
                      <button
                        type="button"
                        onClick={() => {
                          autoStartOnPickRef.current = true;
                          fileInputRef.current?.click();
                        }}
                        className="mt-4 h-9 cursor-pointer rounded-full bg-[#0071e3] px-5 text-[12.5px] font-semibold text-white hover:bg-[#0077ed]"
                      >
                        {wb.choosePdf}
                      </button>
                    </div>
                  ) : (
                    pagesMeta.map((m) => (
                      <CanvasPageCard
                        key={`L-${m.page_index}`}
                        jobId={jobId}
                        dstLang={activeJobLang}
                        meta={m}
                        page={irDoc?.pages.find((p) => p.page_index === m.page_index)}
                        side="left"
                        scale={zoom}
                        imageStamp={imgStamps[m.page_index] || 1}
                        showBoxes={showBoxes}
                        peekingOriginal={false}
                        isTranslating={false}
                        translatingLabel={copy.translatingPage(m.page_index + 1)}
                        selectedBlockId={selectedBlockId}
                        lockedPaywall={false}
                        messages={messages}
                        onSelectBlock={focusBlock}
                        onMoveResizeBlock={() => {}}
                        onUnlockPaywall={() => {}}
                      />
                    ))
                  )}
                </div>
              </section>

              {/* Right: Translated Live Canvas */}
              <section className="relative flex min-h-0 min-w-0 flex-col">
                <div className="flex h-8 flex-none items-center justify-between border-b border-black/[0.06] bg-white/75 px-4 text-[11.5px] font-semibold text-[#0071e3]">
                  <span className="inline-flex items-center gap-2">
                    <span className="h-2 w-2 rounded-full bg-[#0071e3]" />
                    {wb.canvasPane}
                  </span>
                  {running && firstPageReady && (
                    <div className="flex items-center gap-2">
                      <span className="text-[11px] font-medium text-[#6e6e73]">
                        {fastStart
                          ? `${wb.stageFastReady} (${donePages.size}/${pagesMeta.length})`
                          : statusText.includes("(")
                            ? statusText
                            : `${statusText} (${donePages.size}/${pagesMeta.length})`}
                      </span>
                      <button
                        type="button"
                        onClick={() => setPopoverOpen((v) => !v)}
                        className="cursor-pointer rounded-full border border-[#0071e3]/25 bg-white px-2.5 py-0.5 text-[10.5px] font-semibold text-[#0071e3] hover:bg-[#0071e3] hover:text-white"
                      >
                        {wb.stageStepsBtn}
                      </button>
                    </div>
                  )}
                </div>

                {popoverOpen && (
                  <div className="absolute right-4 top-10 z-40 w-[270px] rounded-2xl border border-black/10 bg-white/95 p-3.5 shadow-xl backdrop-blur-xl">
                    <div className="mb-1.5 text-[12px] font-bold text-[#1d1d1f]">{wb.popoverTitle}</div>
                    <StepperTimeline steps={steps} messages={messages} />
                  </div>
                )}

                <ReviewGuideBar
                  items={reviewItems}
                  cursor={reviewCursor}
                  visible={reviewBarVisible && !running}
                  messages={messages}
                  onJump={(delta) => {
                    const pending = reviewItems.filter((x) => !x.checked);
                    if (!pending.length) return;
                    const nextIdx = (reviewCursor + delta + pending.length) % pending.length;
                    setReviewCursor(nextIdx);
                    focusBlock(pending[nextIdx].block, pending[nextIdx].pageIndex);
                  }}
                  onMarkCurrent={() => {
                    const pending = reviewItems.filter((x) => !x.checked);
                    if (!pending.length) return;
                    const cur = pending[reviewCursor % pending.length];
                    setReviewedIds((prev) => new Set(prev).add(cur.block.id));
                  }}
                  onOpenDrawer={() => setReviewDrawerOpen(true)}
                  onDismiss={() => setReviewBarVisible(false)}
                />

                <PipelineOverlayCard visible={running && !firstPageReady} fastStart={fastStart} steps={steps} messages={messages} />

                <div
                  ref={rightBodyRef}
                  onScroll={() => syncScroll("right")}
                  onClick={() => {
                    if (suppressPaneClickRef.current) {
                      suppressPaneClickRef.current = false;
                      return;
                    }
                    setSelectedBlockId(null);
                  }}
                  className="flex-1 overflow-auto px-4 pb-20 pt-2"
                >
                  {!jobId ? (
                    <div className="flex h-full min-h-[260px] items-center justify-center text-[13px] text-[#86868b]">
                      {wb.emptyRight}
                    </div>
                  ) : (
                    pagesMeta.map((m) => (
                      <CanvasPageCard
                        key={`R-${m.page_index}`}
                        jobId={jobId}
                        dstLang={activeJobLang}
                        meta={m}
                        page={irDoc?.pages.find((p) => p.page_index === m.page_index)}
                        side="right"
                        scale={zoom}
                        imageStamp={imgStamps[m.page_index] || 1}
                        showBoxes={showBoxes}
                        peekingOriginal={peeking}
                        isTranslating={running && !donePages.has(m.page_index)}
                        translatingLabel={copy.translatingPage(m.page_index + 1)}
                        selectedBlockId={selectedBlockId}
                        lockedPaywall={!user && m.page_index >= 3}
                        messages={messages}
                        onSelectBlock={focusBlock}
                        onMoveResizeBlock={(bid, nextBbox) => void patchBlock(bid, { layout_bbox: nextBbox })}
                        onDragFinished={() => {
                          suppressPaneClickRef.current = true;
                          window.setTimeout(() => {
                            suppressPaneClickRef.current = false;
                          }, 250);
                        }}
                        onUnlockPaywall={() => {
                          if (!user) {
                            pendingAuthActionRef.current = () => setUnlockModalOpen(true);
                            setAuthModal({ open: true, reason: "unlock" });
                          } else {
                            setUnlockModalOpen(true);
                          }
                        }}
                        onRetranslatePage={(pIdx) => void retranslatePage(pIdx)}
                      />
                    ))
                  )}
                </div>

                {/* Floating Canvas Dock */}
                {jobId && (
                  <div className="absolute bottom-4 left-1/2 z-20 flex -translate-x-1/2 items-center gap-1 rounded-full border border-black/10 bg-white/95 px-2 py-1 shadow-lg backdrop-blur-xl">
                    <button
                      type="button"
                      disabled={!irDoc?.history?.can_undo || busyEdit}
                      onClick={() => void doHistoryStep("undo")}
                      title={copy.undo}
                      className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-full px-2.5 text-[11.5px] font-medium hover:bg-[#f5f5f7] disabled:opacity-35"
                    >
                      <Undo2 className="h-3.5 w-3.5" /> {copy.undo}
                    </button>
                    <button
                      type="button"
                      disabled={!irDoc?.history?.can_redo || busyEdit}
                      onClick={() => void doHistoryStep("redo")}
                      title={copy.redo}
                      className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-full px-2.5 text-[11.5px] font-medium hover:bg-[#f5f5f7] disabled:opacity-35"
                    >
                      <Redo2 className="h-3.5 w-3.5" /> {copy.redo}
                    </button>
                    <span className="mx-1 h-4 w-px bg-black/10" />
                    <button
                      type="button"
                      onPointerDown={() => setPeeking(true)}
                      onPointerUp={() => setPeeking(false)}
                      onPointerLeave={() => setPeeking(false)}
                      className={`inline-flex h-7 cursor-pointer items-center gap-1 rounded-full px-2.5 text-[11.5px] font-medium ${
                        peeking ? "bg-[#0071e3] text-white" : "hover:bg-[#f5f5f7]"
                      }`}
                    >
                      <Eye className="h-3.5 w-3.5" /> {copy.peekSpace}
                    </button>
                  </div>
                )}
              </section>
            </main>

            <BlockInspector
              block={selectedBlock}
              locale={locale}
              messages={messages}
              busy={busyEdit}
              onClose={() => setSelectedBlockId(null)}
              onPatchBlock={patchBlock}
              onRetranslateBlock={retranslateBlock}
              onSampleBg={sampleBg}
            />
          </>
        )}
      </div>

      <ReviewDrawer
        open={reviewDrawerOpen}
        items={reviewItems}
        messages={messages}
        onClose={() => setReviewDrawerOpen(false)}
        onSelectBlock={(b, pIdx) => {
          setReviewDrawerOpen(false);
          focusBlock(b, pIdx);
        }}
        onToggleChecked={(bid) => {
          setReviewedIds((prev) => {
            const next = new Set(prev);
            if (next.has(bid)) next.delete(bid);
            else next.add(bid);
            return next;
          });
        }}
        onRetranslatePage={(pIdx) => void retranslatePage(pIdx)}
      />

      {jobId && (
        <UnlockModal
          open={unlockModalOpen}
          locale={locale}
          jobId={jobId}
          pagesMeta={pagesMeta}
          translateImages={translateImages}
          currentBalance={user?.credits ?? 0}
          initialPageRange={pagesSpec}
          onClose={() => setUnlockModalOpen(false)}
          onRequireAuth={() => {
            setUnlockModalOpen(false);
            pendingAuthActionRef.current = () => setUnlockModalOpen(true);
            setAuthModal({ open: true, reason: "unlock" });
          }}
          onUnlocked={({ balanceAfter, chargedCredits }) => {
            setUnlockModalOpen(false);
            setUser((prev) => {
              if (!prev) return prev;
              const next = { ...prev, credits: balanceAfter };
              saveUserSession(next);
              return next;
            });
            setStatusText(
              locale === "zh"
                ? `已扣 ${chargedCredits} 点并解锁所选页面，正在续跑翻译…`
                : `Charged ${chargedCredits} pts and unlocked selected pages!`
            );
            setStatusTone("done");
          }}
        />
      )}

      <AuthModal
        open={authModal.open}
        reason={authModal.reason}
        hasActiveJob={Boolean(jobId)}
        messages={messages}
        onClose={() => {
          setAuthModal((s) => ({ ...s, open: false }));
          pendingAuthActionRef.current = null;
        }}
        onAuthenticated={(session) => {
          setUser(session);
          setAuthModal((s) => ({ ...s, open: false }));
          const fn = pendingAuthActionRef.current;
          pendingAuthActionRef.current = null;
          if (fn) fn();
        }}
      />
    </div>
  );
}
