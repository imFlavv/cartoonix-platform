import { useEffect, useState, useCallback } from "react";
import { api } from "@/lib/api";
import { toast } from "sonner";
import { ShieldCheck, Download, Search, X, ExternalLink, FileText, ScrollText } from "lucide-react";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";

const input = "w-full px-3 py-2.5 rounded-lg bg-white/5 border border-white/10 focus:border-[#ec1c24] outline-none text-sm";
const fmt = (iso) => (iso ? new Date(iso).toLocaleString("ro-RO", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "—");

export const downloadFile = async (url, filename) => {
  try {
    const res = await api.get(url, { responseType: "blob" });
    const blobUrl = window.URL.createObjectURL(new Blob([res.data], { type: res.headers["content-type"] || "application/octet-stream" }));
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(blobUrl);
    return true;
  } catch (e) {
    let msg = "Nu am putut genera fișierul";
    try {
      const txt = await e.response?.data?.text?.();
      const detail = txt && JSON.parse(txt).detail;
      if (detail) msg = typeof detail === "string" ? detail : msg;
    } catch { /* not JSON */ }
    toast.error(msg, { duration: 10000 });
    return false;
  }
};

const ACTION_LABEL = { credit: "Creditare NIX", debit: "Consum", key_use: "Cheie folosită", key_credit: "Chei primite" };
const SOURCES = ["donation", "shop", "reward", "spin", "xmas_shop", "advent", "voucher", "feedback", "halloween", "admin_grant", "admin_grant_all"];

const Row = ({ k, v, mono }) => (
  <div className="grid grid-cols-[170px_1fr] gap-3 py-1.5 border-b border-white/5 text-sm">
    <span className="text-white/40">{k}</span>
    <span className={`break-all ${mono ? "font-mono text-xs" : ""}`}>{v === null || v === undefined || v === "" ? "—" : String(v)}</span>
  </div>
);

const DetailModal = ({ rec, onClose }) => {
  const st = rec?.stripe || {};
  const rq = rec?.request || {};
  return (
    <Dialog open={!!rec} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="bg-[#141414] border border-white/10 text-white max-w-2xl max-h-[85vh] overflow-y-auto" data-testid="audit-detail-modal">
        <DialogHeader>
          <DialogTitle className="font-display text-xl flex items-center gap-2"><ScrollText className="h-5 w-5 text-[#ffcc00]" /> Operațiunea #{rec?.seq}</DialogTitle>
        </DialogHeader>
        {rec && (
          <div className="space-y-4">
            <div>
              <h4 className="text-xs uppercase text-white/40 font-bold mb-1">Operațiune</h4>
              <Row k="ID operațiune" v={rec.op_id} mono />
              <Row k="Data și ora (exact)" v={rec.created_at} mono />
              <Row k="Tip" v={`${ACTION_LABEL[rec.action] || rec.action} (${rec.asset})`} />
              <Row k="Cantitate" v={rec.amount} />
              <Row k="Sold înainte → după" v={`${rec.balance_before ?? "—"} → ${rec.balance_after ?? "—"}`} />
              <Row k="Sursă" v={rec.source} />
              <Row k="Produs / beneficiu" v={rec.product} />
              <Row k="Cantitate produse" v={rec.quantity} />
              <Row k="ID achiziție" v={rec.purchase_id} mono />
              <Row k="Status" v={rec.status} />
              <Row k="Executat de" v={rec.actor} />
            </div>
            <div>
              <h4 className="text-xs uppercase text-white/40 font-bold mb-1">Utilizator</h4>
              <Row k="ID utilizator" v={rec.user_id} mono />
              <Row k="Username" v={rec.username} />
              <Row k="E-mail" v={rec.email} />
            </div>
            {rec.stripe && (
              <div>
                <h4 className="text-xs uppercase text-white/40 font-bold mb-1">Stripe</h4>
                <Row k="Payment Intent" v={st.payment_intent_id} mono />
                <Row k="Charge" v={st.charge_id} mono />
                <Row k="Checkout Session" v={st.checkout_session_id} mono />
                <Row k="Customer" v={st.customer_id} mono />
                <Row k="Webhook Event" v={st.event_id} mono />
                {rec.stripe_url && (
                  <a href={rec.stripe_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1.5 mt-2 text-sm text-[#a78bfa] hover:underline"><ExternalLink className="h-4 w-4" /> Deschide în Stripe Dashboard</a>
                )}
              </div>
            )}
            <div>
              <h4 className="text-xs uppercase text-white/40 font-bold mb-1">Cerere</h4>
              <Row k="Adresă IP" v={rq.ip} mono />
              <Row k="Sursa IP" v={rq.ip_source} />
              <Row k="Țara (Cloudflare)" v={rq.ip_country} />
              <Row k="CF-Ray" v={rq.cf_ray} mono />
              <Row k="User Agent" v={rq.user_agent} />
              <Row k="ID audit sesiune" v={rq.session_audit_id} mono />
              <Row k="Endpoint" v={rq.method ? `${rq.method} ${rq.path}` : null} mono />
            </div>
            {rec.details && Object.keys(rec.details).length > 0 && (
              <div>
                <h4 className="text-xs uppercase text-white/40 font-bold mb-1">Detalii</h4>
                <pre className="text-xs bg-black/40 rounded-lg p-3 overflow-x-auto">{JSON.stringify(rec.details, null, 2)}</pre>
              </div>
            )}
            <Row k="Hash integritate" v={rec.hash} mono />
            <p className="text-[11px] text-white/30">Operațiunea este nemodificabilă: nu există nicio funcție de editare sau ștergere a logurilor financiare. Păstrare: până la {fmt(rec.expires_at)}.</p>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
};

export const AdminNixAudit = () => {
  const [f, setF] = useState({ user: "", pi: "", ch: "", source: "", action: "", date_from: "", date_to: "" });
  const [applied, setApplied] = useState(f);
  const [data, setData] = useState({ records: [], total: 0, pages: 1, page: 1 });
  const [loading, setLoading] = useState(true);
  const [detail, setDetail] = useState(null);
  const [busy, setBusy] = useState("");

  const params = useCallback((extra = {}) => {
    const p = {};
    Object.entries(applied).forEach(([k, v]) => { if (v && String(v).trim()) p[k] = String(v).trim(); });
    return { ...p, ...extra };
  }, [applied]);

  const load = useCallback(async (page = 1) => {
    setLoading(true);
    try {
      const { data: d } = await api.get("/admin/nix-audit", { params: params({ page, per_page: 20 }) });
      setData(d);
    } catch {
      toast.error("Nu am putut încărca logurile de audit");
    } finally {
      setLoading(false);
    }
  }, [params]);

  useEffect(() => { load(1); }, [load]);

  const exportAs = async (format) => {
    setBusy(format);
    const qs = new URLSearchParams(params({ format })).toString();
    await downloadFile(`/admin/nix-audit/export?${qs}`, `nix_audit.${format}`);
    setBusy("");
  };

  const verify = async () => {
    setBusy("verify");
    try {
      const { data: r } = await api.get("/admin/nix-audit/verify");
      if (r.ok) toast.success(`Integritate OK: ${r.records} înregistrări, fără modificări sau lipsuri.`);
      else toast.error(`Atenție: ${r.tampered.length} modificate, ${r.gaps.length} lipsuri în secvență.`);
    } catch {
      toast.error("Verificarea a eșuat");
    } finally {
      setBusy("");
    }
  };

  const set = (k) => (e) => setF((o) => ({ ...o, [k]: e.target.value }));
  const hasFilters = Object.values(applied).some(Boolean);

  return (
    <div className="space-y-4" data-testid="admin-nix-audit">
      <div>
        <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><ShieldCheck className="h-6 w-6 text-[#22c55e]" /> Istoric NIX — audit complet</h2>
        <p className="text-sm text-white/50">Fiecare creditare și consum de NIX și chei Mystery Box, cu sold înainte/după, IP real (Cloudflare), dispozitiv și ID-urile Stripe. Logurile sunt doar pentru citire.</p>
      </div>
      <form
        onSubmit={(e) => { e.preventDefault(); setApplied(f); }}
        className="bg-[#141414] border border-white/10 rounded-2xl p-5 space-y-3"
      >
        <div className="grid sm:grid-cols-3 gap-3">
          <div>
            <label className="text-xs text-white/50 mb-1 block">Utilizator (ID, username, e-mail)</label>
            <div className="relative"><Search className="h-4 w-4 absolute left-3 top-1/2 -translate-y-1/2 text-white/30" /><input data-testid="audit-filter-user" value={f.user} onChange={set("user")} className={`${input} pl-9`} /></div>
          </div>
          <div>
            <label className="text-xs text-white/50 mb-1 block">Stripe Payment Intent ID</label>
            <input data-testid="audit-filter-pi" value={f.pi} onChange={set("pi")} className={`${input} font-mono`} placeholder="pi_..." />
          </div>
          <div>
            <label className="text-xs text-white/50 mb-1 block">Stripe Charge ID</label>
            <input data-testid="audit-filter-ch" value={f.ch} onChange={set("ch")} className={`${input} font-mono`} placeholder="ch_..." />
          </div>
          <div>
            <label className="text-xs text-white/50 mb-1 block">Sursă</label>
            <select data-testid="audit-filter-source" value={f.source} onChange={set("source")} className={input}>
              <option value="">Toate</option>
              {SOURCES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </div>
          <div className="grid grid-cols-2 gap-3 sm:col-span-2">
            <div>
              <label className="text-xs text-white/50 mb-1 block">De la data</label>
              <input data-testid="audit-filter-from" type="date" value={f.date_from} onChange={set("date_from")} className={input} />
            </div>
            <div>
              <label className="text-xs text-white/50 mb-1 block">Până la data</label>
              <input data-testid="audit-filter-to" type="date" value={f.date_to} onChange={set("date_to")} className={input} />
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="submit" data-testid="audit-apply-filters" className="px-4 py-2 rounded-lg bg-[#ec1c24] text-white text-sm font-bold hover:bg-[#ff2d36]">Filtrează</button>
          {hasFilters && (
            <button type="button" onClick={() => { const e = { user: "", pi: "", ch: "", source: "", action: "", date_from: "", date_to: "" }; setF(e); setApplied(e); }} className="inline-flex items-center gap-1.5 text-xs text-white/50 hover:text-white"><X className="h-3.5 w-3.5" /> Șterge filtrele</button>
          )}
          <div className="ml-auto flex flex-wrap gap-2">
            <button type="button" data-testid="audit-verify-btn" onClick={verify} disabled={!!busy} className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold disabled:opacity-50"><ShieldCheck className="h-4 w-4" /> Verifică integritatea</button>
            <button type="button" data-testid="audit-export-csv" onClick={() => exportAs("csv")} disabled={!!busy} className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold disabled:opacity-50"><Download className="h-4 w-4" /> {busy === "csv" ? "Se exportă..." : "Export CSV complet"}</button>
            <button type="button" data-testid="audit-export-pdf" onClick={() => exportAs("pdf")} disabled={!!busy} className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold disabled:opacity-50"><FileText className="h-4 w-4" /> {busy === "pdf" ? "Se exportă..." : "Export PDF (English)"}</button>
          </div>
        </div>
      </form>

      <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
        {loading ? (
          <p className="text-white/40 text-sm py-6 text-center">Se încarcă...</p>
        ) : data.records.length === 0 ? (
          <p className="text-white/40 text-sm py-6 text-center" data-testid="audit-empty">Nicio operațiune pentru acest filtru.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="audit-list">
              <thead>
                <tr className="text-left text-white/40 text-xs uppercase border-b border-white/10">
                  <th className="py-2 pr-3">#</th><th className="py-2 pr-3">Data</th><th className="py-2 pr-3">Utilizator</th>
                  <th className="py-2 pr-3">Operațiune</th><th className="py-2 pr-3">Cant.</th><th className="py-2 pr-3">Sold înainte → după</th>
                  <th className="py-2 pr-3">Produs / beneficiu</th><th className="py-2 pr-3">IP</th><th className="py-2 pr-3"></th>
                </tr>
              </thead>
              <tbody>
                {data.records.map((r) => (
                  <tr key={r.op_id} data-testid={`audit-row-${r.seq}`} className="border-b border-white/5 align-top">
                    <td className="py-2.5 pr-3 text-white/40 font-mono text-xs">{r.seq}</td>
                    <td className="py-2.5 pr-3 text-white/70 whitespace-nowrap">{fmt(r.created_at)}</td>
                    <td className="py-2.5 pr-3"><p className="font-semibold">{r.username || "—"}</p><p className="text-xs text-white/40">{r.email}</p></td>
                    <td className="py-2.5 pr-3 whitespace-nowrap">{ACTION_LABEL[r.action] || r.action} <span className="text-white/30 text-xs">({r.asset} · {r.source})</span></td>
                    <td className={`py-2.5 pr-3 font-bold ${r.amount >= 0 ? "text-[#22c55e]" : "text-[#ec1c24]"}`}>{r.amount >= 0 ? "+" : ""}{r.amount}</td>
                    <td className="py-2.5 pr-3 whitespace-nowrap">{r.balance_before ?? "—"} → {r.balance_after ?? "—"}</td>
                    <td className="py-2.5 pr-3 max-w-[240px]"><p className="truncate" title={r.product}>{r.product}</p></td>
                    <td className="py-2.5 pr-3 font-mono text-xs text-white/50">{r.request?.ip || "—"}</td>
                    <td className="py-2.5 pr-3 whitespace-nowrap">
                      <button data-testid={`audit-detail-${r.seq}`} onClick={() => setDetail(r)} className="px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold">Detalii</button>
                      {r.stripe_url && <a href={r.stripe_url} target="_blank" rel="noreferrer" title="Stripe Dashboard" className="ml-1 inline-flex align-middle p-1.5 rounded-lg bg-[#635bff]/20 text-[#a78bfa] hover:bg-[#635bff]/30"><ExternalLink className="h-3.5 w-3.5" /></a>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data.pages > 1 && (
          <div className="flex items-center justify-center gap-3 mt-4">
            <button onClick={() => load(Math.max(1, data.page - 1))} disabled={data.page <= 1} className="px-3 py-1.5 rounded-lg bg-white/5 border border-white/10 text-sm disabled:opacity-40">Înapoi</button>
            <span className="text-sm text-white/50">Pagina {data.page} / {data.pages} · {data.total} operațiuni</span>
            <button onClick={() => load(Math.min(data.pages, data.page + 1))} disabled={data.page >= data.pages} className="px-3 py-1.5 rounded-lg bg-white/5 border border-white/10 text-sm disabled:opacity-40">Înainte</button>
          </div>
        )}
      </div>
      <DetailModal rec={detail} onClose={() => setDetail(null)} />
    </div>
  );
};
