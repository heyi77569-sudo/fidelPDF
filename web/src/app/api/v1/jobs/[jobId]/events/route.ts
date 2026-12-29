import { NextRequest } from "next/server";

export const dynamic = "force-dynamic";
export const runtime = "nodejs";

const API_ORIGIN = process.env.FIDELPDF_API_ORIGIN || "http://127.0.0.1:8000";

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ jobId: string }> }
) {
  const { jobId } = await context.params;
  const search = request.nextUrl.search || "";
  const upstreamUrl = `${API_ORIGIN}/api/v1/jobs/${encodeURIComponent(jobId)}/events${search}`;

  const forwardHeaders: Record<string, string> = {
    Accept: "text/event-stream",
    "Accept-Encoding": "identity",
    "Cache-Control": "no-cache",
  };
  const cookie = request.headers.get("cookie");
  if (cookie) forwardHeaders.Cookie = cookie;
  const auth = request.headers.get("authorization");
  if (auth) forwardHeaders.Authorization = auth;
  const lastEventId = request.headers.get("last-event-id");
  if (lastEventId) forwardHeaders["Last-Event-ID"] = lastEventId;

  const upstream = await fetch(upstreamUrl, {
    method: "GET",
    headers: forwardHeaders,
    cache: "no-store",
    signal: request.signal,
  });

  if (!upstream.ok || !upstream.body) {
    const bodyText = await upstream.text().catch(() => "SSE upstream unavailable");
    return new Response(bodyText, {
      status: upstream.status || 502,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }

  const reader = upstream.body.getReader();
  const encoder = new TextEncoder();

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(": connected\n\n"));
      const pump = async () => {
        try {
          while (true) {
            const { done, value } = await reader.read();
            if (done) {
              controller.close();
              break;
            }
            if (value && value.byteLength > 0) {
              controller.enqueue(value);
            }
          }
        } catch {
          try {
            controller.close();
          } catch {
            // already closed
          }
        }
      };
      void pump();
    },
    cancel() {
      void reader.cancel().catch(() => {});
    },
  });

  return new Response(stream, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-cache, no-transform",
      "Content-Encoding": "none",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
      "X-FidelPDF-SSE-Proxy": "stream",
    },
  });
}
