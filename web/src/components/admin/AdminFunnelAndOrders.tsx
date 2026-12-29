"use client";

import { useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { apiJson, PlatformApiError } from "@/lib/platformApi";

interface FunnelResp {
  days: number;
  paid_orders: number;
  revenue_cents: number;
  by_source_slug: { source_slug: string; uploads: number; unlocked_jobs: number; credits_spent: number }[];
}

interface OrderRow {
  id: string;
  user_id: string;
  email: string;
  provider: string;
  provider_order_id: string | null;
  sku: string;
  amount_cents: number;
  credits_granted: number;
  status: string;
  created_at: string;
}

export function AdminFunnelTab() {
  const [days, setDays] = useState(7);
  const [data, setData] = useState<FunnelResp | null>(null);
  const [err, setErr] = useState("");

  const load = async (d: number) => {
    setErr("");
    try {
      setData(await apiJson<FunnelResp>(`/api/v1/admin/funnel?days=${d}`));
    } catch (e) {
      setErr(e instanceof PlatformApiError ? e.message : "Failed to load funnel");
    }
  };

  useEffect(() => {
    void load(days);
  }, [days]);

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <div className="flex gap-2">
          {[7, 30, 90].map((d) => (
            <button key={d} type="button" onClick={() => setDays(d)} className={`h-8 cursor-pointer rounded-full px-3.5 text-[12px] font-semibold ${days === d ? "bg-[#0071e3] text-white" : "border border-black/10 bg-white text-[#6e6e73]"}`}>
              {d}d
            </button>
          ))}
        </div>
        <button type="button" onClick={() => void load(days)} className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-full border border-black/10 bg-white px-3.5 text-[12px] font-semibold">
          <RefreshCw className="h-3.5 w-3.5" /> Refresh
        </button>
      </div>
      {err && <div className="rounded-xl bg-red-50 px-4 py-2 text-[12.5px] text-red-700">{err}</div>}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className="rounded-3xl border border-black/[0.08] bg-white p-5">
          <div className="text-[12px] text-[#6e6e73]">Revenue ({days}d)</div>
          <div className="mt-1 text-[30px] font-extrabold tabular-nums">
            ${(((data?.revenue_cents || 0) / 100)).toFixed(2)}
          </div>
        </div>
        <div className="rounded-3xl border border-black/[0.08] bg-white p-5">
          <div className="text-[12px] text-[#6e6e73]">Paid Orders ({days}d)</div>
          <div className="mt-1 text-[30px] font-extrabold tabular-nums">{data?.paid_orders ?? 0}</div>
        </div>
      </div>
      <div className="overflow-x-auto rounded-3xl border border-black/[0.08] bg-white p-5">
        <h3 className="mb-3 text-[14px] font-bold">Conversion by SEO `source_slug`</h3>
        <table className="w-full text-left text-[12.5px]">
          <thead className="border-b border-black/[0.08] text-[#86868b]">
            <tr><th className="py-2 pr-4">Source Slug</th><th className="py-2 pr-4">Uploads</th><th className="py-2 pr-4">Unlocked</th><th className="py-2">Credits Spent</th></tr>
          </thead>
          <tbody className="divide-y divide-black/[0.05]">
            {(data?.by_source_slug || []).map((r) => (
              <tr key={r.source_slug}>
                <td className="py-2 pr-4 font-mono">{r.source_slug}</td>
                <td className="py-2 pr-4 tabular-nums">{r.uploads}</td>
                <td className="py-2 pr-4 tabular-nums">{r.unlocked_jobs}</td>
                <td className="py-2 tabular-nums font-semibold text-[#0071e3]">{r.credits_spent}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function AdminOrdersAndUsersTab() {
  const [statusFilter, setStatusFilter] = useState("");
  const [orders, setOrders] = useState<OrderRow[]>([]);
  const [targetUid, setTargetUid] = useState("");
  const [delta, setDelta] = useState("15");
  const [reason, setReason] = useState("");
  const [revokeReason, setRevokeReason] = useState("");
  const [msg, setMsg] = useState("");

  const loadOrders = async (st = statusFilter) => {
    const q = st ? `?status=${encodeURIComponent(st)}` : "";
    const res = await apiJson<{ orders: OrderRow[] }>(`/api/v1/admin/orders${q}`);
    setOrders(res.orders || []);
  };

  useEffect(() => {
    void loadOrders(statusFilter);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter]);

  const manualFulfill = async (orderId: string) => {
    setMsg("");
    const res = await apiJson<{ granted_credits: number; balance_after: number }>(`/api/v1/admin/orders/${orderId}/fulfill`, {
      method: "POST",
      body: JSON.stringify({ provider_order_id: `manual_${Date.now()}`, reason: "Admin console manual fulfill" }),
    });
    setMsg(`Order fulfilled: +${res.granted_credits} pts (balance ${res.balance_after})`);
    void loadOrders();
  };

  const adjustCredits = async (e: React.FormEvent) => {
    e.preventDefault();
    setMsg("");
    const res = await apiJson<{ delta: number; balance_after: number }>(`/api/v1/admin/users/${encodeURIComponent(targetUid.trim())}/credits`, {
      method: "POST",
      body: JSON.stringify({ delta: Number(delta), reason: reason.trim(), idempotency_key: `adm:${targetUid.trim()}:${Date.now()}` }),
    });
    setMsg(`Adjusted ${res.delta > 0 ? "+" : ""}${res.delta} pts -> balance ${res.balance_after}`);
  };

  const revokeSessions = async () => {
    if (!targetUid.trim() || !revokeReason.trim()) return;
    const res = await apiJson<{ new_token_version: number }>(`/api/v1/admin/users/${encodeURIComponent(targetUid.trim())}/revoke`, {
      method: "POST",
      body: JSON.stringify({ reason: revokeReason.trim() }),
    });
    setMsg(`Revoked sessions -> token_version=${res.new_token_version}`);
  };

  return (
    <div className="space-y-6">
      {msg && <div className="rounded-xl border border-[#0fb978]/30 bg-[#0fb978]/10 px-4 py-2 text-[12.5px] font-semibold text-[#166534]">{msg}</div>}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <form onSubmit={(e) => void adjustCredits(e)} className="space-y-2.5 rounded-3xl border border-black/[0.08] bg-white p-5">
          <h3 className="text-[14px] font-bold">Manual Credit Grant / Deduct (Audited)</h3>
          <input required value={targetUid} onChange={(e) => setTargetUid(e.target.value)} placeholder="Target User UUID" className="h-9 w-full rounded-xl border border-black/15 px-3 text-[12.5px] font-mono" />
          <div className="grid grid-cols-3 gap-2">
            <input required type="number" value={delta} onChange={(e) => setDelta(e.target.value)} className="h-9 rounded-xl border border-black/15 px-3 text-[12.5px]" />
            <input required value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Mandatory reason (e.g. B2B trial)" className="col-span-2 h-9 rounded-xl border border-black/15 px-3 text-[12.5px]" />
          </div>
          <button type="submit" className="h-9 cursor-pointer rounded-full bg-[#0071e3] px-4 text-[12.5px] font-semibold text-white">Apply Credit Adjust</button>
        </form>
        <div className="space-y-2.5 rounded-3xl border border-black/[0.08] bg-white p-5">
          <h3 className="text-[14px] font-bold">Force Revoke User Sessions</h3>
          <input value={revokeReason} onChange={(e) => setRevokeReason(e.target.value)} placeholder="Revocation reason (uses Target User UUID on left)" className="h-9 w-full rounded-xl border border-black/15 px-3 text-[12.5px]" />
          <button type="button" onClick={() => void revokeSessions()} className="h-9 cursor-pointer rounded-full bg-red-600 px-4 text-[12.5px] font-semibold text-white">Increment token_version & Revoke</button>
        </div>
      </div>
      <div className="overflow-x-auto rounded-3xl border border-black/[0.08] bg-white p-5">
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-[14px] font-bold">Payment Orders</h3>
          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="h-8 rounded-full border border-black/15 px-3 text-[12px]">
            <option value="">All Status</option><option value="pending">pending</option><option value="paid">paid</option><option value="refunded">refunded</option>
          </select>
        </div>
        <table className="w-full text-left text-[12px]">
          <thead className="border-b border-black/[0.08] text-[#86868b]">
            <tr><th className="py-2 pr-3">Email</th><th className="py-2 pr-3">SKU</th><th className="py-2 pr-3">Amount</th><th className="py-2 pr-3">Status</th><th className="py-2">Action</th></tr>
          </thead>
          <tbody className="divide-y divide-black/[0.05]">
            {orders.map((o) => (
              <tr key={o.id}>
                <td className="py-2 pr-3">{o.email}</td>
                <td className="py-2 pr-3 font-mono">{o.sku}</td>
                <td className="py-2 pr-3">${(o.amount_cents / 100).toFixed(2)}</td>
                <td className="py-2 pr-3 font-semibold">{o.status}</td>
                <td className="py-2">
                  {o.status !== "paid" && <button type="button" onClick={() => void manualFulfill(o.id)} className="cursor-pointer rounded-full bg-[#1d1d1f] px-3 py-1 text-[11px] font-semibold text-white">Manual Fulfill</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
