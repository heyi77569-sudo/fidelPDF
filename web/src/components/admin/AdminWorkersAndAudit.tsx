"use client";

import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { apiJson } from "@/lib/platformApi";

interface WorkersResp {
  workers: {
    worker_id: string;
    host_name: string;
    queues: string[];
    capabilities: string[];
    active_tasks: number;
    rss_mb: number;
    status: string;
    last_seen_at: string;
  }[];
  queue_depths: { queue_name: string; status: string; cnt: number }[];
}

interface AuditRow {
  id: number;
  actor_user_id: string;
  action: string;
  target_id: string | null;
  meta: Record<string, unknown>;
  created_at: string;
}

export function AdminWorkersTab() {
  const [data, setData] = useState<WorkersResp | null>(null);
  const [requeueJobId, setRequeueJobId] = useState("");
  const [msg, setMsg] = useState("");

  const load = async () => setData(await apiJson<WorkersResp>("/api/v1/admin/workers"));

  useEffect(() => {
    void load();
  }, []);

  const requeue = async (e: React.FormEvent) => {
    e.preventDefault();
    const res = await apiJson<{ requeued_task_ids: number[] }>(
      `/api/v1/admin/jobs/${encodeURIComponent(requeueJobId.trim())}/requeue`,
      { method: "POST" }
    );
    setMsg(`Requeued task IDs: ${res.requeued_task_ids.join(", ") || "none"}`);
    setRequeueJobId("");
    void load();
  };

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <div className="flex flex-wrap gap-2">
          {(data?.queue_depths || []).map((q) => (
            <span key={`${q.queue_name}-${q.status}`} className="rounded-full border border-black/10 bg-white px-3 py-1 text-[12px] font-semibold">
              {q.queue_name} · {q.status}: <b className="text-[#0071e3]">{q.cnt}</b>
            </span>
          ))}
        </div>
        <button type="button" onClick={() => void load()} className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full border border-black/10 bg-white px-3.5 text-[12px] font-semibold">
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>

      <form onSubmit={(e) => void requeue(e)} className="flex flex-wrap gap-2 rounded-3xl border border-black/[0.08] bg-white p-4">
        <input required value={requeueJobId} onChange={(e) => setRequeueJobId(e.target.value)} placeholder="Dead/failed Job UUID to requeue" className="h-9 flex-1 rounded-xl border border-black/15 px-3 font-mono text-[12.5px]" />
        <button type="submit" className="h-9 cursor-pointer rounded-full bg-[#0071e3] px-4 text-[12.5px] font-semibold text-white">Requeue Job</button>
        {msg && <div className="w-full text-[12px] font-semibold text-[#166534]">{msg}</div>}
      </form>

      <div className="overflow-x-auto rounded-3xl border border-black/[0.08] bg-white p-5">
        <h3 className="mb-3 text-[14px] font-bold">Active Worker Heartbeats</h3>
        <table className="w-full text-left text-[12px]">
          <thead className="border-b border-black/[0.08] text-[#86868b]">
            <tr><th className="py-2 pr-3">Worker ID</th><th className="py-2 pr-3">Host</th><th className="py-2 pr-3">Status</th><th className="py-2 pr-3">Active</th><th className="py-2">Last Seen</th></tr>
          </thead>
          <tbody className="divide-y divide-black/[0.05]">
            {(data?.workers || []).map((w) => (
              <tr key={w.worker_id}>
                <td className="py-2 pr-3 font-mono">{w.worker_id}</td>
                <td className="py-2 pr-3">{w.host_name}</td>
                <td className="py-2 pr-3 font-semibold">{w.status}</td>
                <td className="py-2 pr-3 tabular-nums">{w.active_tasks}</td>
                <td className="py-2 text-[#86868b]">{new Date(w.last_seen_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function AdminAuditLogsTab() {
  const [action, setAction] = useState("");
  const [targetId, setTargetId] = useState("");
  const [logs, setLogs] = useState<AuditRow[]>([]);

  const load = async () => {
    const qs = new URLSearchParams();
    if (action.trim()) qs.set("action", action.trim());
    if (targetId.trim()) qs.set("target_id", targetId.trim());
    const q = qs.toString() ? `?${qs.toString()}` : "";
    const res = await apiJson<{ logs: AuditRow[] }>(`/api/v1/admin/audit-logs${q}`);
    setLogs(res.logs || []);
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2 rounded-3xl border border-black/[0.08] bg-white p-4">
        <input value={action} onChange={(e) => setAction(e.target.value)} placeholder="Filter action (e.g. admin.seo_publish)" className="h-9 flex-1 rounded-xl border border-black/15 px-3 text-[12.5px]" />
        <input value={targetId} onChange={(e) => setTargetId(e.target.value)} placeholder="Filter target_id" className="h-9 flex-1 rounded-xl border border-black/15 px-3 text-[12.5px]" />
        <button type="button" onClick={() => void load()} className="h-9 cursor-pointer rounded-full bg-[#1d1d1f] px-4 text-[12.5px] font-semibold text-white">Filter</button>
      </div>
      <div className="overflow-x-auto rounded-3xl border border-black/[0.08] bg-white p-5">
        <table className="w-full text-left text-[12px]">
          <thead className="border-b border-black/[0.08] text-[#86868b]">
            <tr><th className="py-2 pr-3">ID</th><th className="py-2 pr-3">Action</th><th className="py-2 pr-3">Target</th><th className="py-2 pr-3">Meta</th><th className="py-2">Time</th></tr>
          </thead>
          <tbody className="divide-y divide-black/[0.05]">
            {logs.map((l) => (
              <tr key={l.id}>
                <td className="py-2 pr-3 tabular-nums">{l.id}</td>
                <td className="py-2 pr-3 font-mono text-[#0071e3]">{l.action}</td>
                <td className="py-2 pr-3 font-mono">{l.target_id || "-"}</td>
                <td className="py-2 pr-3 font-mono text-[11px] text-[#6e6e73]">{JSON.stringify(l.meta)}</td>
                <td className="py-2 text-[#86868b]">{new Date(l.created_at).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
