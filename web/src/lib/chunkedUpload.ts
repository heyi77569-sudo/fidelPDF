export const CHUNKED_UPLOAD_THRESHOLD_BYTES = 10 * 1024 * 1024; // 10 MB

export interface UploadProgressInfo {
  phase: "uploading" | "merging";
  percent: number;
  uploadedChunks: number;
  totalChunks: number;
  loadedBytes: number;
  totalBytes: number;
}

export interface AdaptiveUploadOptions {
  dstLang: string;
  preset: string;
  translateImages: boolean;
  pagesSpec?: string;
  thresholdBytes?: number;
  concurrency?: number;
  maxRetries?: number;
  retryBaseDelayMs?: number;
  signal?: AbortSignal;
  fetchImpl?: typeof fetch;
  storage?: Pick<Storage, "getItem" | "setItem" | "removeItem"> | null;
  onProgress?: (info: UploadProgressInfo) => void;
}

export interface UploadFileLike {
  readonly size: number;
  readonly name?: string;
  readonly lastModified?: number;
  slice(start?: number, end?: number, contentType?: string): Blob;
}

async function parseResponseJson(res: Response): Promise<Record<string, unknown>> {
  const raw = await res.text();
  let parsed: Record<string, unknown> = {};
  try {
    parsed = raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
  } catch {
    parsed = { message: raw || `HTTP ${res.status}` };
  }
  if (!res.ok) {
    const msg = String(parsed.message || parsed.detail || `HTTP ${res.status}`);
    const err = new Error(msg) as Error & { status?: number; code?: string };
    err.status = res.status;
    if (typeof parsed.code === "string") err.code = parsed.code;
    throw err;
  }
  return parsed;
}

async function sha256Hex(blob: Blob): Promise<string | null> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) return null;
  try {
    const buf = await blob.arrayBuffer();
    const digest = await subtle.digest("SHA-256", buf);
    return Array.from(new Uint8Array(digest))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  } catch {
    return null;
  }
}

function isRetryableStatus(status?: number): boolean {
  if (!status) return true; // Network failure
  return status === 408 || status === 429 || status >= 500;
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function defaultStorage(): Pick<Storage, "getItem" | "setItem" | "removeItem"> | null {
  try {
    return typeof window !== "undefined" ? window.sessionStorage : null;
  } catch {
    return null;
  }
}

export async function uploadPdfAdaptive(
  file: UploadFileLike,
  opts: AdaptiveUploadOptions
): Promise<Record<string, unknown>> {
  const fetchFn = opts.fetchImpl ?? globalThis.fetch.bind(globalThis);
  const threshold = opts.thresholdBytes ?? CHUNKED_UPLOAD_THRESHOLD_BYTES;
  const filename = file.name || "upload.pdf";

  // Small-file fast path: single multipart POST /api/v1/jobs (zero extra RTT)
  if (file.size <= threshold) {
    opts.onProgress?.({
      phase: "uploading",
      percent: 25,
      uploadedChunks: 0,
      totalChunks: 1,
      loadedBytes: 0,
      totalBytes: file.size,
    });
    const fd = new FormData();
    fd.append("file", file as unknown as Blob, filename);
    fd.append("dst_lang", opts.dstLang);
    fd.append("preset", opts.preset);
    if (opts.pagesSpec?.trim()) fd.append("pages", opts.pagesSpec.trim());
    fd.append("translate_images", opts.translateImages ? "true" : "false");
    fd.append("async_parse", "true");
    fd.append("fast_first_pages", "3");
    const res = await fetchFn("/api/v1/jobs", { method: "POST", body: fd, signal: opts.signal });
    const data = await parseResponseJson(res);
    opts.onProgress?.({
      phase: "merging",
      percent: 100,
      uploadedChunks: 1,
      totalChunks: 1,
      loadedBytes: file.size,
      totalBytes: file.size,
    });
    return data;
  }

  // Large-file path: resumable chunked upload (5 MB chunks, 3-way concurrency, retry + O(1) server merge)
  const store = opts.storage === undefined ? defaultStorage() : opts.storage;
  const resumeKey = `fidelpdf_up:${filename}:${file.size}:${file.lastModified ?? 0}:${opts.dstLang}:${opts.preset}:${opts.translateImages ? 1 : 0}`;
  let uploadId = "";
  let chunkSize = 0;
  let totalChunks = 0;
  const uploadedSet = new Set<number>();

  const savedId = store?.getItem(resumeKey) || "";
  if (savedId) {
    try {
      const statusRes = await fetchFn(`/api/v1/uploads/${encodeURIComponent(savedId)}`, {
        method: "GET",
        signal: opts.signal,
      });
      if (statusRes.ok) {
        const st = await parseResponseJson(statusRes);
        if (Number(st.file_size) === file.size && Number(st.chunk_size) > 0 && Number(st.total_chunks) > 0) {
          uploadId = String(st.upload_id);
          chunkSize = Number(st.chunk_size);
          totalChunks = Number(st.total_chunks);
          for (const idx of (st.uploaded_chunks as number[]) || []) {
            uploadedSet.add(Number(idx));
          }
        }
      } else {
        store?.removeItem(resumeKey);
      }
    } catch {
      store?.removeItem(resumeKey);
    }
  }

  if (!uploadId) {
    const initRes = await fetchFn("/api/v1/uploads/init", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        filename,
        file_size: file.size,
        dst_lang: opts.dstLang,
        preset: opts.preset,
        translate_images: opts.translateImages,
      }),
      signal: opts.signal,
    });
    const initData = await parseResponseJson(initRes);
    uploadId = String(initData.upload_id);
    chunkSize = Number(initData.chunk_size);
    totalChunks = Number(initData.total_chunks);
    try {
      store?.setItem(resumeKey, uploadId);
    } catch {
      // ignore storage quota errors
    }
  }

  const chunkLen = (idx: number): number =>
    idx < totalChunks - 1 ? chunkSize : Math.max(0, file.size - idx * chunkSize);
  let doneChunks = uploadedSet.size;
  let loadedBytes = Array.from(uploadedSet).reduce((acc, idx) => acc + chunkLen(idx), 0);

  const emitProgress = (phase: "uploading" | "merging", forcedPercent?: number) => {
    const pct =
      forcedPercent ??
      (file.size > 0 ? Math.min(95, Math.max(1, Math.round((loadedBytes / file.size) * 95))) : 95);
    opts.onProgress?.({
      phase,
      percent: pct,
      uploadedChunks: doneChunks,
      totalChunks,
      loadedBytes: Math.min(loadedBytes, file.size),
      totalBytes: file.size,
    });
  };
  emitProgress("uploading");

  const pending: number[] = [];
  for (let i = 0; i < totalChunks; i += 1) {
    if (!uploadedSet.has(i)) pending.push(i);
  }
  const concurrency = Math.max(1, Math.min(6, opts.concurrency ?? 3));
  const maxRetries = Math.max(0, opts.maxRetries ?? 3);
  const retryBase = Math.max(1, opts.retryBaseDelayMs ?? 400);
  let cursor = 0;

  async function uploadSingleChunk(idx: number): Promise<void> {
    const start = idx * chunkSize;
    const end = Math.min(file.size, start + chunkSize);
    const slice = file.slice(start, end);
    const checksum = await sha256Hex(slice);
    const headers: Record<string, string> = { "Content-Type": "application/octet-stream" };
    if (checksum) headers["X-Chunk-SHA256"] = checksum;

    for (let attempt = 0; attempt <= maxRetries; attempt += 1) {
      if (opts.signal?.aborted) throw new DOMException("Aborted", "AbortError");
      try {
        const res = await fetchFn(
          `/api/v1/uploads/${encodeURIComponent(uploadId)}/chunks/${idx}`,
          { method: "PUT", headers, body: slice, signal: opts.signal }
        );
        await parseResponseJson(res);
        doneChunks += 1;
        loadedBytes += end - start;
        emitProgress("uploading");
        return;
      } catch (err) {
        if ((err as { name?: string })?.name === "AbortError") throw err;
        const status = (err as { status?: number })?.status;
        if (attempt >= maxRetries || !isRetryableStatus(status)) throw err;
        await sleep(retryBase * 2 ** attempt, opts.signal);
      }
    }
  }

  const workers = Array.from({ length: Math.min(concurrency, pending.length) }, async () => {
    while (cursor < pending.length) {
      const idx = pending[cursor];
      cursor += 1;
      await uploadSingleChunk(idx);
    }
  });
  await Promise.all(workers);

  emitProgress("merging", 97);
  const completeRes = await fetchFn(`/api/v1/uploads/${encodeURIComponent(uploadId)}/complete`, {
    method: "POST",
    signal: opts.signal,
  });
  const finalData = await parseResponseJson(completeRes);
  try {
    store?.removeItem(resumeKey);
  } catch {
    // ignore
  }
  emitProgress("merging", 100);
  return finalData;
}
