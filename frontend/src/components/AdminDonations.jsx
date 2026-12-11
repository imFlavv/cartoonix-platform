import { useEffect, useState, useCallback } from "react";
import { api } from "@/lib/api";
import { toast } from "sonner";
import { HandCoins, Download, Search, X, History, Coins, Receipt, Heart, ExternalLink, FileWarning, RefreshCcw, Copy, FileSpreadsheet, CreditCard, Building2 } from "lucide-react";
import { AdminNixAudit, downloadFile } from "@/components/AdminNixAudit";
import { NixCoin } from "@/components/NixCoin";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";

const input = "w-full px-3 py-2.5 rounded-lg bg-white/5 border border-white/10 focus:border-[#ec1c24] outline-none text-sm";

const fmtDate = (iso) => (iso ? new Date(iso).toLocaleString("ro-RO", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");

const downloadBlob = async (url, filename) => {
  try {
    const res = await api.get(url, { responseType: "blob" });
    const blobUrl = window.URL.createObjectURL(new Blob([res.data], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.URL.revokeObjectURL(blobUrl);
  } catch {
    toast.error("Nu am putut exporta fișierul");
  }
};

// Sync Stripe ids (pi_/ch_) for ONE transaction or ONE user; shows Stripe's exact error if it fails.
export const syncStripe = async (body) => {
  try {
    const { data } = await api.post("/admin/stripe/reconcile", { dry_run: false, limit: 100, ...body });
    const ok = data.matched.length;
    const bad = [...data.ambiguous.map((a) => `${a.session_id?.slice(0, 18)}…: ${a.reason}`), ...data.errors.map((e) => `${e.session_id?.slice(0, 18)}…: ${e.error}`)];
    if (ok && !bad.length) toast.success(`Sincronizat: ${ok} tranzacți${ok === 1 ? "e" : "i"} cu ID-uri Stripe.`);
    else if (!ok && !bad.length) toast(data.candidates ? "Nimic de sincronizat." : "Nu există tranzacții fără ID-uri Stripe.");
    else toast.error(`${ok} sincronizate, ${bad.length} cu probleme`, { description: bad.slice(0, 3).join("\n"), duration: 12000 });
    return data;
  } catch (e) {
    toast.error(e.response?.data?.detail || "Sincronizarea cu Stripe a eșuat");
    return null;
  }
};

const ENTITY_FIELDS = [
  ["stripe_merchant", "Stripe Registered Merchant", "Firma înregistrată în contul Stripe (nume, CUI, adresă)"],
  ["platform_operator", "Platform Operator", "Firma care operează platforma"],
  ["invoice_issuer", "Invoice Issuer", "Firma care emite facturile"],
  ["platform_name", "Platform Name", "Ex: Cartoonix"],
  ["platform_url", "Platform URL", "Ex: https://cartoonix.ro"],
];

const LegalEntities = () => {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState(null);
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (open && !form) api.get("/admin/settings/legal-entities").then(({ data }) => setForm(data)).catch(() => toast.error("Nu am putut încărca datele juridice")); }, [open, form]);
  const save = async () => {
    setSaving(true);
    try { const { data } = await api.post("/admin/settings/legal-entities", form); setForm(data); toast.success("Datele juridice au fost salvate"); }
    catch { toast.error("Salvarea a eșuat"); } finally { setSaving(false); }
  };
  return (
    <div className="bg-[#141414] border border-white/10 rounded-2xl p-5" data-testid="legal-entities">
      <button onClick={() => setOpen((o) => !o)} className="w-full flex items-center gap-2 text-left" data-testid="legal-entities-toggle">
        <Building2 className="h-5 w-5 text-[#38bdf8]" />
        <span className="font-display text-lg">Date juridice pentru rapoartele de dispută</span>
        <span className="ml-auto text-xs text-white/40">{open ? "Ascunde" : "Editează"}</span>
      </button>
      {open && form && (
        <div className="mt-4 space-y-3">
          <p className="text-xs text-white/50">Apar în fiecare raport PDF (și pentru tranzacțiile vechi). Câmpurile goale folosesc datele de pe facturi.</p>
          {ENTITY_FIELDS.map(([k, label, ph]) => (
            <div key={k}>
              <label className="text-xs text-white/50 mb-1 block">{label}</label>
              <input data-testid={`legal-${k}`} value={form[k] || ""} onChange={(e) => setForm((f) => ({ ...f, [k]: e.target.value }))} placeholder={ph} className={input} />
            </div>
          ))}
          <button onClick={save} disabled={saving} data-testid="legal-entities-save" className="px-4 py-2 rounded-lg bg-[#ec1c24] text-white text-sm font-bold disabled:opacity-50">{saving ? "Se salvează..." : "Salvează"}</button>
        </div>
      )}
    </div>
  );
};

const LedgerRow = ({ e }) => (
  <div data-testid={`ledger-entry-${e.created_at}`} className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.03] border border-white/5">
    <div className="min-w-0">
      <p className="text-sm font-semibold truncate">{e.description}</p>
      <p className="text-xs text-white/40">{fmtDate(e.created_at)}</p>
    </div>
    <span className={`flex items-center gap-1 font-bold shrink-0 ${e.points >= 0 ? "text-[#22c55e]" : "text-[#ec1c24]"}`}>
      <NixCoin className="h-4 w-4" /> {e.points >= 0 ? "+" : ""}{e.points}
    </span>
  </div>
);

const UserLedgerModal = ({ userId, onClose, onSynced }) => {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [syncing, setSyncing] = useState(false);

  useEffect(() => {
    if (!userId) return;
    setLoading(true);
    api.get(`/admin/users/${userId}/nix-ledger`)
      .then(({ data }) => setData(data))
      .catch(() => toast.error("Nu am putut încărca istoricul utilizatorului"))
      .finally(() => setLoading(false));
  }, [userId]);

  return (
    <Dialog open={!!userId} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="bg-[#141414] border border-white/10 text-white max-w-2xl max-h-[85vh] overflow-y-auto" data-testid="user-ledger-modal">
        <DialogHeader>
          <DialogTitle className="font-display text-xl flex items-center gap-2">
            <History className="h-5 w-5 text-[#ffcc00]" /> Istoric NIX — {data?.user?.name || "Se încarcă..."}
          </DialogTitle>
        </DialogHeader>
        {loading ? (
          <p className="text-white/40 text-sm py-6 text-center">Se încarcă...</p>
        ) : !data ? (
          <p className="text-white/40 text-sm py-6 text-center">Nu am găsit date.</p>
        ) : (
          <div className="space-y-5">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="rounded-xl bg-black/30 border border-white/10 p-3">
                <p className="text-[11px] text-white/40 uppercase">Email</p>
                <p className="text-sm font-semibold truncate">{data.user.email}</p>
              </div>
              <div className="rounded-xl bg-black/30 border border-white/10 p-3">
                <p className="text-[11px] text-white/40 uppercase">Sold curent</p>
                <p className="text-sm font-bold text-[#c084fc] flex items-center gap-1"><NixCoin className="h-3.5 w-3.5" /> {data.user.points} NIX</p>
              </div>
              <div className="rounded-xl bg-black/30 border border-white/10 p-3">
                <p className="text-[11px] text-white/40 uppercase">Total donat</p>
                <p className="text-sm font-bold text-[#ec1c24]">{data.donations_total_ron} RON</p>
              </div>
              <div className="rounded-xl bg-black/30 border border-white/10 p-3">
                <p className="text-[11px] text-white/40 uppercase">NIX din donații</p>
                <p className="text-sm font-bold text-[#22c55e]">+{data.donations_total_nix}</p>
              </div>
            </div>
            <div className="flex items-center justify-between">
              <h3 className="font-display text-lg">Toate tranzacțiile NIX</h3>
              <button
                data-testid="sync-user-stripe-btn"
                disabled={syncing}
                onClick={async () => { setSyncing(true); const r = await syncStripe({ user_id: userId }); setSyncing(false); if (r) onSynced?.(); }}
                className="ml-auto mr-2 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#635bff]/20 text-[#a78bfa] hover:bg-[#635bff]/30 text-xs font-bold transition-colors disabled:opacity-50"
              >
                <RefreshCcw className={`h-3.5 w-3.5 ${syncing ? "animate-spin" : ""}`} /> Sincronizează Stripe (acest utilizator)
              </button>
              <button
                data-testid="terms-proof-btn"
                onClick={() => downloadFile(`/admin/terms-proof?user=${encodeURIComponent(userId)}`, "terms_acceptance_proof.pdf")}
                className="mr-2 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold transition-colors"
              >
                <FileWarning className="h-3.5 w-3.5" /> Proof of T&C Acceptance
              </button>
              <button
                data-testid="export-user-ledger-btn"
                onClick={() => downloadBlob(`/admin/users/${userId}/nix-ledger/export`, `istoric_nix_${data.user.name || userId}.csv`)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold transition-colors"
              >
                <Download className="h-3.5 w-3.5" /> Exportă CSV
              </button>
            </div>
            {data.ledger.length === 0 ? (
              <p className="text-white/40 text-sm py-6 text-center">Nicio tranzacție NIX încă.</p>
            ) : (
              <div className="space-y-2" data-testid="user-ledger-list">
                {data.ledger.map((e, i) => <LedgerRow key={i} e={e} />)}
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
};

export const AdminDonations = () => {
  const [donations, setDonations] = useState([]);
  const [totals, setTotals] = useState({ total_ron: 0, total_nix: 0, count: 0 });
  const [q, setQ] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [pi, setPi] = useState("");
  const [ch, setCh] = useState("");
  const [evidenceBusy, setEvidenceBusy] = useState(null);
  const [syncBusy, setSyncBusy] = useState(null);
  const [extraBusy, setExtraBusy] = useState(null);

  const exportRecords = async (d) => {
    setExtraBusy(`rec-${d.session_id}`);
    await downloadFile(`/admin/donations/${encodeURIComponent(d.session_id)}/evidence-data?kind=records`, `original_records_${d.session_id.slice(0, 24)}.csv`);
    setExtraBusy(null);
  };
  const exportStripe = async (d) => {
    setExtraBusy(`stripe-${d.session_id}`);
    try {
      const { data } = await api.get(`/admin/donations/${encodeURIComponent(d.session_id)}/evidence-data`, { params: { kind: "stripe" } });
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
      const a = document.createElement("a");
      a.href = url; a.download = `stripe_payment_details_${d.payment_intent_id || d.session_id.slice(0, 24)}.json`;
      document.body.appendChild(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } catch (e) { toast.error(e.response?.data?.detail || "Nu am putut prelua detaliile Stripe"); }
    setExtraBusy(null);
  };
  const copyResponse = async (d) => {
    setExtraBusy(`resp-${d.session_id}`);
    try {
      const { data } = await api.get(`/admin/donations/${encodeURIComponent(d.session_id)}/evidence-data`, { params: { kind: "response" } });
      await navigator.clipboard.writeText(data.text);
      toast.success("Răspunsul de dispută (în engleză) a fost copiat");
    } catch (e) { toast.error(e.response?.data?.detail || "Nu am putut copia răspunsul"); }
    setExtraBusy(null);
  };
  const [recon, setRecon] = useState(null);
  const [reconBusy, setReconBusy] = useState(false);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(1);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [detailUserId, setDetailUserId] = useState(null);
  const PER_PAGE = 15;

  const load = useCallback(async (p = page) => {
    setLoading(true);
    try {
      const params = { page: p, per_page: PER_PAGE };
      if (q.trim()) params.q = q.trim();
      if (dateFrom) params.date_from = dateFrom;
      if (dateTo) params.date_to = dateTo;
      if (pi.trim()) params.pi = pi.trim();
      if (ch.trim()) params.ch = ch.trim();
      const { data } = await api.get("/admin/donations", { params });
      setDonations(data.donations || []);
      setTotals(data.totals || { total_ron: 0, total_nix: 0, count: 0 });
      setPages(data.pages || 1);
      setPage(data.page || 1);
    } catch {
      toast.error("Nu am putut încărca donațiile");
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q, dateFrom, dateTo, pi, ch]);

  useEffect(() => { load(1); }, [q, dateFrom, dateTo, pi, ch]); // eslint-disable-line react-hooks/exhaustive-deps

  const clearFilters = () => { setQ(""); setDateFrom(""); setDateTo(""); setPi(""); setCh(""); };

  const generateEvidence = async (d) => {
    setEvidenceBusy(d.session_id);
    const ok = await downloadFile(`/admin/donations/${encodeURIComponent(d.session_id)}/dispute-evidence`, `dispute_evidence_${d.payment_intent_id || d.session_id}.pdf`);
    if (ok) toast.success("Documentul de dispută a fost generat");
    setEvidenceBusy(null);
  };

  const runReconcile = async (dryRun) => {
    if (!dryRun && !window.confirm("Se face backup, apoi se salvează ID-urile Stripe verificate (separat, fără a modifica datele originale). Continui?")) return;
    setReconBusy(true);
    try {
      const { data } = await api.post("/admin/stripe/reconcile", { dry_run: dryRun, limit: 40 });
      setRecon(data);
      if (!dryRun) { toast.success(`Reconciliere aplicată: ${data.matched.length} tranzacții`); load(1); }
    } catch (e) {
      toast.error(e.response?.data?.detail || "Reconcilierea a eșuat");
    } finally {
      setReconBusy(false);
    }
  };

  const exportCsv = async () => {
    setExporting(true);
    const params = new URLSearchParams();
    if (q.trim()) params.set("q", q.trim());
    if (dateFrom) params.set("date_from", dateFrom);
    if (dateTo) params.set("date_to", dateTo);
    if (pi.trim()) params.set("pi", pi.trim());
    if (ch.trim()) params.set("ch", ch.trim());
    await downloadBlob(`/admin/donations/export?${params.toString()}`, `donatii_cartoonix.csv`);
    setExporting(false);
  };

  return (
    <div className="space-y-6" data-testid="admin-donations">
      <div>
        <h2 className="font-display text-2xl mb-1 flex items-center gap-2"><HandCoins className="h-6 w-6 text-[#ec1c24]" /> Loguri donații</h2>
        <p className="text-sm text-white/50">Cine a donat, cât, când a fost creditat în NIX — și pe ce a consumat utilizatorul acei NIX. Util pentru cereri de refund pe tranzacții deja onorate.</p>
      </div>

      {/* Summary cards (reflect current filter) */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div data-testid="donations-total-ron" className="rounded-2xl border border-[#ec1c24]/30 bg-gradient-to-br from-[#1a0a0b] to-[#0f0f0f] p-5">
          <div className="flex items-center justify-between mb-1"><p className="text-xs uppercase tracking-wide text-white/50 font-semibold">Total donat (filtrat)</p><Heart className="h-5 w-5 text-[#ec1c24]" /></div>
          <span className="font-display text-4xl text-[#ec1c24]">{totals.total_ron} RON</span>
        </div>
        <div data-testid="donations-total-nix" className="rounded-2xl border border-[#c084fc]/30 bg-gradient-to-br from-[#160a1a] to-[#0f0f0f] p-5">
          <div className="flex items-center justify-between mb-1"><p className="text-xs uppercase tracking-wide text-white/50 font-semibold">NIX creditat (filtrat)</p><Coins className="h-5 w-5 text-[#c084fc]" /></div>
          <span className="font-display text-4xl text-[#c084fc]">{totals.total_nix}</span>
        </div>
        <div data-testid="donations-count" className="rounded-2xl border border-[#ffcc00]/30 bg-gradient-to-br from-[#1a1607] to-[#0f0f0f] p-5">
          <div className="flex items-center justify-between mb-1"><p className="text-xs uppercase tracking-wide text-white/50 font-semibold">Nr. donații</p><Receipt className="h-5 w-5 text-[#ffcc00]" /></div>
          <span className="font-display text-4xl text-[#ffcc00]">{totals.count}</span>
        </div>
      </div>

      {/* Filters */}
      <div className="bg-[#141414] border border-white/10 rounded-2xl p-5">
        <div className="grid sm:grid-cols-4 gap-3 items-end">
          <div className="sm:col-span-2">
            <label className="text-xs text-white/50 mb-1 block">Caută donator (nume, email, ID tranzacție)</label>
            <div className="relative">
              <Search className="h-4 w-4 absolute left-3 top-1/2 -translate-y-1/2 text-white/30" />
              <input data-testid="donations-search-input" value={q} onChange={(e) => setQ(e.target.value)} className={`${input} pl-9`} placeholder="Ex: ana@exemplu.ro" />
            </div>
          </div>
          <div>
            <label className="text-xs text-white/50 mb-1 block">De la data</label>
            <input data-testid="donations-date-from" type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className={input} />
          </div>
          <div>
            <label className="text-xs text-white/50 mb-1 block">Până la data</label>
            <input data-testid="donations-date-to" type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className={input} />
          </div>
        </div>
        <div className="grid sm:grid-cols-2 gap-3 mt-3">
          <div>
            <label className="text-xs text-white/50 mb-1 block">Stripe Payment Intent ID</label>
            <input data-testid="donations-filter-pi" value={pi} onChange={(e) => setPi(e.target.value)} className={`${input} font-mono`} placeholder="pi_..." />
          </div>
          <div>
            <label className="text-xs text-white/50 mb-1 block">Stripe Charge ID</label>
            <input data-testid="donations-filter-ch" value={ch} onChange={(e) => setCh(e.target.value)} className={`${input} font-mono`} placeholder="ch_..." />
          </div>
        </div>
        <div className="flex items-center gap-3 mt-4">
          {(q || dateFrom || dateTo || pi || ch) && (
            <button data-testid="donations-clear-filters" onClick={clearFilters} className="inline-flex items-center gap-1.5 text-xs text-white/50 hover:text-white">
              <X className="h-3.5 w-3.5" /> Șterge filtrele
            </button>
          )}
          <button
            data-testid="donations-export-btn"
            onClick={exportCsv}
            disabled={exporting}
            className="ml-auto inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-[#ec1c24] text-white text-sm font-bold hover:bg-[#ff2d36] transition-colors disabled:opacity-60"
          >
            <Download className="h-4 w-4" /> {exporting ? "Se exportă..." : "Exportă CSV"}
          </button>
        </div>
      </div>

      {/* Donations table */}
      <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6">
        {loading ? (
          <p className="text-white/40 text-sm py-6 text-center">Se încarcă...</p>
        ) : donations.length === 0 ? (
          <p className="text-white/40 text-sm py-6 text-center">Nicio donație găsită pentru acest filtru.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm" data-testid="donations-list">
              <thead>
                <tr className="text-left text-white/40 text-xs uppercase border-b border-white/10">
                  <th className="py-2 pr-3">Creditat pe</th>
                  <th className="py-2 pr-3">Donator</th>
                  <th className="py-2 pr-3">Sumă</th>
                  <th className="py-2 pr-3">NIX creditat</th>
                  <th className="py-2 pr-3">Stripe</th>
                  <th className="py-2 pr-3"></th>
                </tr>
              </thead>
              <tbody>
                {donations.map((d) => (
                  <tr key={d.session_id} data-testid={`donation-row-${d.session_id}`} className="border-b border-white/5 align-top">
                    <td className="py-2.5 pr-3 text-white/70 whitespace-nowrap">{fmtDate(d.credited_at)}</td>
                    <td className="py-2.5 pr-3">
                      <p className="font-semibold">{d.user_name}</p>
                      <p className="text-xs text-white/40">{d.user_email}</p>
                    </td>
                    <td className="py-2.5 pr-3 font-semibold text-[#ec1c24] whitespace-nowrap">{d.amount} {d.currency}</td>
                    <td className="py-2.5 pr-3">
                      <span className="flex items-center gap-1 font-bold text-[#c084fc]"><NixCoin className="h-4 w-4" /> +{d.points}</span>
                      {d.bonus_percent > 0 && <span className="text-[11px] text-white/30">(bază {d.base_points} + {d.bonus_percent}% bonus)</span>}
                    </td>
                    <td className="py-2.5 pr-3 font-mono text-[11px] text-white/50 max-w-[220px]">
                      <p className="truncate" title={d.payment_intent_id || ""}>{d.payment_intent_id || <span className="text-white/25">pi: lipsă</span>}</p>
                      <p className="truncate" title={d.charge_id || ""}>{d.charge_id || <span className="text-white/25">ch: lipsă</span>}</p>
                      <p className="truncate text-white/30" title={d.session_id}>{d.session_id}</p>
                      {d.reconciled && <span className="inline-block mt-0.5 px-1.5 py-0.5 rounded bg-[#ffcc00]/15 text-[#ffcc00] text-[10px] font-sans font-bold" title={`${d.reconciliation?.source} · ${d.reconciliation?.reconciled_at}`}>recuperat ulterior</span>}
                      {d.balance_after != null && <p className="text-white/30 font-sans">sold {d.balance_before} → {d.balance_after}</p>}
                    </td>
                    <td className="py-2.5 pr-3 space-y-1.5">
                      <button
                        data-testid={`donation-evidence-${d.session_id}`}
                        onClick={() => generateEvidence(d)}
                        disabled={evidenceBusy === d.session_id}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#ec1c24]/15 text-[#ff6b70] hover:bg-[#ec1c24]/25 text-xs font-bold transition-colors whitespace-nowrap disabled:opacity-50"
                      >
                        <FileWarning className="h-3.5 w-3.5" /> {evidenceBusy === d.session_id ? "Se generează..." : "Generate Dispute Evidence"}
                      </button>
                      <div className="flex gap-1">
                        <button title="Export Original Transaction Records – CSV" data-testid={`donation-records-${d.session_id}`} disabled={!!extraBusy} onClick={() => exportRecords(d)} className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 disabled:opacity-50"><FileSpreadsheet className="h-3.5 w-3.5" /></button>
                        <button title="Export Stripe Payment Details" data-testid={`donation-stripe-details-${d.session_id}`} disabled={!!extraBusy} onClick={() => exportStripe(d)} className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 disabled:opacity-50"><CreditCard className="h-3.5 w-3.5" /></button>
                        <button title="Copy Dispute Response (English)" data-testid={`donation-copy-response-${d.session_id}`} disabled={!!extraBusy} onClick={() => copyResponse(d)} className="p-1.5 rounded-lg bg-white/10 hover:bg-white/20 disabled:opacity-50"><Copy className="h-3.5 w-3.5" /></button>
                      </div>
                      {(!d.payment_intent_id || !d.charge_id) && (
                        <button
                          data-testid={`donation-sync-${d.session_id}`}
                          disabled={syncBusy === d.session_id}
                          onClick={async () => { setSyncBusy(d.session_id); const r = await syncStripe({ session_id: d.session_id }); setSyncBusy(null); if (r) load(page); }}
                          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#ffcc00]/15 text-[#ffcc00] hover:bg-[#ffcc00]/25 text-xs font-bold whitespace-nowrap w-fit disabled:opacity-50"
                        >
                          <RefreshCcw className={`h-3.5 w-3.5 ${syncBusy === d.session_id ? "animate-spin" : ""}`} /> Sincronizează pi_/ch_
                        </button>
                      )}
                      {d.stripe_url && (
                        <a href={d.stripe_url} target="_blank" rel="noreferrer" data-testid={`donation-stripe-link-${d.session_id}`} className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#635bff]/15 text-[#a78bfa] hover:bg-[#635bff]/25 text-xs font-bold whitespace-nowrap w-fit">
                          <ExternalLink className="h-3.5 w-3.5" /> Stripe Dashboard
                        </a>
                      )}
                      {d.user_id && (
                        <button
                          data-testid={`donation-detail-${d.session_id}`}
                          onClick={() => setDetailUserId(d.user_id)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold transition-colors whitespace-nowrap"
                        >
                          <History className="h-3.5 w-3.5" /> Istoric NIX
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {pages > 1 && (
          <div className="flex items-center justify-center gap-3 mt-4" data-testid="donations-pager">
            <button onClick={() => load(Math.max(1, page - 1))} disabled={page <= 1} className="px-3 py-1.5 rounded-lg bg-white/5 border border-white/10 text-sm text-white/70 hover:bg-white/10 disabled:opacity-40 disabled:cursor-not-allowed">Înapoi</button>
            <span className="text-sm text-white/50">Pagina {page} / {pages}</span>
            <button onClick={() => load(Math.min(pages, page + 1))} disabled={page >= pages} className="px-3 py-1.5 rounded-lg bg-white/5 border border-white/10 text-sm text-white/70 hover:bg-white/10 disabled:opacity-40 disabled:cursor-not-allowed">Înainte</button>
          </div>
        )}
      </div>

      {/* Historical reconciliation */}
      <div className="bg-[#141414] border border-white/10 rounded-2xl p-5" data-testid="stripe-reconcile">
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1">
            <h3 className="font-display text-lg flex items-center gap-2"><RefreshCcw className="h-5 w-5 text-[#ffcc00]" /> Recuperare date Stripe pentru tranzacțiile vechi</h3>
            <p className="text-xs text-white/50">Caută în Stripe Payment Intent / Charge pentru plățile vechi, după ID-ul sesiunii salvat. Se salvează doar potrivirile verificate fără ambiguitate, separat de datele originale, după un backup.</p>
          </div>
          <button data-testid="reconcile-dry-run" onClick={() => runReconcile(true)} disabled={reconBusy} className="px-3 py-2 rounded-lg bg-white/10 hover:bg-white/20 text-xs font-bold disabled:opacity-50">{reconBusy ? "Se verifică..." : "Verifică (fără modificări)"}</button>
          {recon?.dry_run && recon.matched.length > 0 && (
            <button data-testid="reconcile-apply" onClick={() => runReconcile(false)} disabled={reconBusy} className="px-3 py-2 rounded-lg bg-[#ec1c24] text-white text-xs font-bold disabled:opacity-50">Aplică ({recon.matched.length})</button>
          )}
        </div>
        {recon && (
          <div className="mt-3 text-xs text-white/70 space-y-1" data-testid="reconcile-result">
            <p>{recon.dry_run ? "Simulare" : "Aplicat"} (mod Stripe: {recon.stripe_mode}): {recon.candidates} tranzacții fără ID-uri Stripe · procesate acum {recon.processed} · {recon.matched.length} potrivite · {recon.ambiguous.length} ambigue · {recon.errors.length} erori · rămase {recon.remaining}{recon.backup ? ` · backup: ${recon.backup}` : ""}</p>
            {recon.ambiguous.slice(0, 10).map((a) => <p key={a.session_id} className="text-white/40 font-mono">{a.session_id}: {a.reason}</p>)}
            {recon.errors.slice(0, 10).map((a) => <p key={a.session_id} className="text-[#ff6b70] font-mono">{a.session_id}: {a.error}</p>)}
          </div>
        )}
      </div>

      <LegalEntities />

      <AdminNixAudit />

      <UserLedgerModal userId={detailUserId} onClose={() => setDetailUserId(null)} onSynced={() => load(page)} />
    </div>
  );
};
