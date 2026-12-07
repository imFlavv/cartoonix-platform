import { useEffect, useState } from "react";
import { Link, useParams, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { ArrowLeft, Gift, Mail, HeartHandshake, CalendarDays, Truck, ShieldCheck, Users, Loader2 } from "lucide-react";
import { NavBar } from "@/components/NavBar";
import { api } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";
import { AdventCalendar } from "@/components/AdventCalendar";
import { CHAT_BG_CHRISTMAS, XMAS_GIF, XMAS_LETTER_IMG } from "@/data/constants";

const SECTIONS = [
  { slug: "schimb", banner: "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/f044b2f6d49bd0b2_Christmas%20Letter%20Exchange%20Banner.png", title: "Schimbul de scrisori", desc: "Vezi câte scrisori ai și pe ce le poți schimba.", icon: Gift, color: "#ffcc00" },
  { slug: "scrisoare", banner: "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/b3f6159db1cb63da_Scrisoare%20pentru%20Mo%C8%99%20Cr%C4%83ciun.png", title: "Scrisoare pentru Moș Crăciun", desc: "Scrie-i Moșului ce îți dorești de Crăciun.", icon: Mail, color: "#ec1c24" },
  { slug: "donatii", banner: "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/e8fce1c1416c26a3_Christmas%20Donation%20Box%20Banner.png", title: "Crăciun pentru Fiecare Familie", desc: "Donează pentru pachete cu alimente pentru familiile nevoiașe.", icon: HeartHandshake, color: "#22c55e" },
  { slug: "advent", banner: "https://customer-assets-gfyr7b9c.emergentagent.net/job_sandbox-review-7--629z5rb4/artifacts/c3632655919a3040_Festive%20Advent%20Calendar%20Banner.png", title: "Calendar Advent", desc: "Câte o surpriză în fiecare zi până la Crăciun.", icon: CalendarDays, color: "#38bdf8" },
];

const Card = ({ children, className = "" }) => (
  <div className={`rounded-3xl border border-white/10 bg-[#0f0f12]/85 backdrop-blur-md p-6 md:p-8 ${className}`}>{children}</div>
);

const HUB_LINKS = [
  { to: "/spin", testid: "craciun-link-spin", alt: "Mystery Box – folosește o cheie și descoperă o recompensă surpriză", scale: "91.2%", img: "https://customer-assets-agu9un31.emergentagent.net/job_verifica-rapid-1--1u0cuodx/artifacts/545205ddc7f5af36_Mystery%20Box_%20Surpriz%C4%83%20de%20Cr%C4%83ciun.png" },
  { to: "/concursuri", testid: "craciun-link-concursuri", alt: "Concursuri tematice de Crăciun", scale: "96.6%", img: "https://customer-assets-agu9un31.emergentagent.net/job_verifica-rapid-1--1u0cuodx/artifacts/d9b844cf7205b0e1_Festive%20Themed%20Contests%20Banner.png" },
];

const BackLink = () => (
  <Link to="/craciun" data-testid="craciun-back-hub" className="inline-flex items-center gap-2 text-sm text-white/60 hover:text-white mb-5">
    <ArrowLeft className="h-4 w-4" /> Înapoi la Crăciun
  </Link>
);

const inputCls = "w-full rounded-xl bg-white/5 border border-white/10 px-4 py-3 text-white placeholder:text-white/30 focus:outline-none focus:border-[#ec1c24]/60";

// ---------- Hub ----------
const Hub = () => (
  <div className="text-center">
    <img src={XMAS_GIF} alt="Crăciun Fericit" className="w-28 md:w-36 mx-auto drop-shadow-[0_10px_30px_rgba(0,0,0,0.6)]" />
    <h1 className="font-display text-5xl md:text-7xl mt-2 drop-shadow-[0_4px_24px_rgba(236,28,36,0.7)]">Crăciun pe Cartoonix</h1>
    <p className="mt-3 text-white/75 max-w-xl mx-auto">Alege unde vrei să mergi. 🎄</p>
    <div className="mt-8 grid sm:grid-cols-2 lg:grid-cols-3 gap-4 md:gap-5 max-w-5xl mx-auto items-center">
      {[
        { key: SECTIONS[0].slug, to: `/craciun/${SECTIONS[0].slug}`, testid: `craciun-tab-${SECTIONS[0].slug}`, alt: SECTIONS[0].title, img: SECTIONS[0].banner },
        { key: SECTIONS[1].slug, to: `/craciun/${SECTIONS[1].slug}`, testid: `craciun-tab-${SECTIONS[1].slug}`, alt: SECTIONS[1].title, img: SECTIONS[1].banner },
        { key: "spin", ...HUB_LINKS[0] },
        { key: SECTIONS[2].slug, to: `/craciun/${SECTIONS[2].slug}`, testid: `craciun-tab-${SECTIONS[2].slug}`, alt: SECTIONS[2].title, img: SECTIONS[2].banner },
        { key: SECTIONS[3].slug, to: `/craciun/${SECTIONS[3].slug}`, testid: `craciun-tab-${SECTIONS[3].slug}`, alt: SECTIONS[3].title, img: SECTIONS[3].banner },
        { key: "concursuri", ...HUB_LINKS[1] },
      ].map((c) => (
        <Link key={c.key} to={c.to} data-testid={c.testid} aria-label={c.alt} className="block transition-transform duration-300 hover:-translate-y-1 hover:scale-[1.02] focus:outline-none focus-visible:ring-2 focus-visible:ring-[#ffcc00] rounded-3xl">
          {/* new banners have less transparent padding; scale them so the visible card matches the others */}
          <img src={c.img} alt={c.alt} className="h-auto mx-auto drop-shadow-[0_12px_30px_rgba(0,0,0,0.55)]" style={{ width: c.scale || "100%" }} draggable={false} />
        </Link>
      ))}
    </div>
  </div>
);

// ---------- Letters shop ----------
const LettersShop = () => {
  const [data, setData] = useState(null);
  useEffect(() => { api.get("/xmas/shop").then((r) => setData(r.data)).catch(() => setData({ letters: 0, items: [] })); }, []);
  const { setUser } = useAuth();
  const [buying, setBuying] = useState(null);
  const buy = async (it) => {
    if (!window.confirm(`Schimbi ${it.cost} scrisori pe ${it.title}?`)) return;
    setBuying(it.id);
    try {
      const { data: r } = await api.post(`/xmas/shop/${it.id}/buy`);
      setData((d) => ({ ...d, letters: r.letters }));
      if (r.user) setUser(r.user);
      toast.success(`Ai primit: ${r.item}`);
    } catch (e) {
      toast.error(e.response?.data?.detail || "Schimbul nu a reușit.");
    } finally {
      setBuying(null);
    }
  };
  return (
    <Card>
      <BackLink />
      <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
        <div>
          <h1 className="font-display text-4xl">Schimbul de scrisori</h1>
          <p className="text-white/60 text-sm">Câștigi scrisori la roata norocului. Schimbă-le pe premii de Crăciun!</p>
        </div>
        <div className="flex items-center gap-3 rounded-2xl bg-white/5 border border-white/10 px-4 py-3" data-testid="xmas-letters-count">
          <img src={XMAS_LETTER_IMG} alt="Scrisoare" className="h-10 w-10 object-contain" />
          <div>
            <p className="text-xs text-white/50">Scrisorile tale</p>
            <p className="font-display text-2xl leading-none">{data ? data.letters : "…"}</p>
          </div>
        </div>
      </div>
      <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {(data?.items || []).map((it) => (
          <div key={it.id} className="rounded-2xl border border-white/10 bg-white/[0.03] p-4 text-center flex flex-col" data-testid={`xmas-shop-item-${it.id}`}>
            <img src={it.img} alt={it.title} className="h-16 w-16 object-contain mx-auto mb-3" />
            <p className="font-bold">{it.title}</p>
            <p className="text-xs text-white/50 mt-1 flex-1">{it.desc}</p>
            <button
              onClick={() => buy(it)}
              disabled={!data || data.letters < it.cost || buying === it.id}
              data-testid={`xmas-shop-buy-${it.id}`}
              className="mt-4 w-full py-2.5 rounded-xl text-sm font-semibold flex items-center justify-center gap-2 transition-colors bg-[#ec1c24] hover:bg-[#ff2a33] text-white disabled:bg-white/10 disabled:text-white/50 disabled:cursor-not-allowed"
            >
              {buying === it.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <img src={XMAS_LETTER_IMG} alt="" className="h-4 w-4 object-contain" />} {it.cost} · Schimbă
            </button>
          </div>
        ))}
      </div>
    </Card>
  );
};

// ---------- Letter to Santa ----------
const SantaLetter = () => {
  const { user } = useAuth();
  const [form, setForm] = useState({ name: user?.nickname || user?.name || "", wish: "", notes: "" });
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    if (!form.name.trim() || !form.wish.trim()) { toast.error("Completează numele și ce îți dorești de Crăciun."); return; }
    setSending(true);
    try {
      await api.post("/xmas/letters", form);
      setSent(true);
      toast.success("Scrisoarea a plecat spre Polul Nord! 🎅");
    } catch (err) {
      toast.error(err.response?.data?.detail || "Nu s-a putut trimite scrisoarea.");
    } finally {
      setSending(false);
    }
  };
  return (
    <Card className="max-w-2xl mx-auto">
      <BackLink />
      <div className="flex items-center gap-4 mb-6">
        <img src={XMAS_LETTER_IMG} alt="Scrisoare" className="h-16 w-16 object-contain" />
        <div>
          <h1 className="font-display text-4xl">Scrisoare pentru Moș Crăciun</h1>
          <p className="text-white/60 text-sm">Spune-i Moșului ce îți dorești. Îți promitem că o citește!</p>
        </div>
      </div>
      {sent ? (
        <div className="text-center py-8" data-testid="santa-letter-sent">
          <p className="text-5xl mb-3">🎅✉️</p>
          <h2 className="font-display text-3xl mb-2">Scrisoarea a fost trimisă!</h2>
          <p className="text-white/60 mb-6">Spiridușii au dus-o deja la Moș Crăciun. Fii cuminte până la Crăciun!</p>
          <button onClick={() => { setSent(false); setForm((f) => ({ ...f, wish: "", notes: "" })); }} className="px-6 py-3 rounded-full bg-white/10 hover:bg-white/15 font-semibold">Scrie altă scrisoare</button>
        </div>
      ) : (
        <form onSubmit={submit} className="space-y-4" data-testid="santa-letter-form">
          <div>
            <label className="text-sm text-white/70 mb-1.5 block">Numele tău *</label>
            <input data-testid="santa-name" className={inputCls} value={form.name} maxLength={80} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Cum te cheamă?" />
          </div>
          <div>
            <label className="text-sm text-white/70 mb-1.5 block">Ce îți dorești de Crăciun? *</label>
            <textarea data-testid="santa-wish" className={`${inputCls} min-h-[120px]`} value={form.wish} maxLength={2000} onChange={(e) => setForm({ ...form, wish: e.target.value })} placeholder="Dragă Moș Crăciun, anul acesta îmi doresc..." />
          </div>
          <div>
            <label className="text-sm text-white/70 mb-1.5 block">Alte precizări</label>
            <textarea data-testid="santa-notes" className={`${inputCls} min-h-[80px]`} value={form.notes} maxLength={2000} onChange={(e) => setForm({ ...form, notes: e.target.value })} placeholder="Opțional" />
          </div>
          <button type="submit" disabled={sending} data-testid="santa-submit" className="w-full py-3.5 rounded-xl bg-[#ec1c24] hover:bg-[#d01017] font-bold disabled:opacity-60 flex items-center justify-center gap-2">
            {sending && <Loader2 className="h-4 w-4 animate-spin" />} Trimite scrisoarea către Moș Crăciun
          </button>
        </form>
      )}
    </Card>
  );
};

// ---------- Charity fundraiser ----------
const PRESETS = [20, 50, 100, 200];
const Fundraiser = () => {
  const { user } = useAuth();
  const [params, setParams] = useSearchParams();
  const [summary, setSummary] = useState(null);
  const [form, setForm] = useState({ name: user?.nickname || user?.name || "", amount: 50, message: "" });
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState(null); // null | checking | paid | pending
  const sessionId = params.get("session_id");

  const loadSummary = () => api.get("/xmas/donations/summary").then((r) => setSummary(r.data)).catch(() => {});
  useEffect(() => { loadSummary(); }, []);

  useEffect(() => {
    if (!sessionId) return undefined;
    let tries = 0; let stop = false;
    setStatus("checking");
    const poll = async () => {
      if (stop) return;
      try {
        const r = await api.get(`/payments/status/${sessionId}`);
        if (r.data.payment_status === "paid") { setStatus("paid"); loadSummary(); return; }
      } catch (_) { /* keep polling */ }
      tries += 1;
      if (tries < 8) setTimeout(poll, 2000); else setStatus("pending");
    };
    poll();
    return () => { stop = true; };
  }, [sessionId]);

  const submit = async (e) => {
    e.preventDefault();
    const amount = Number(form.amount);
    if (!form.name.trim()) { toast.error("Introdu numele tău."); return; }
    if (!amount || amount < 10) { toast.error("Suma minimă este 10 RON."); return; }
    setLoading(true);
    try {
      const r = await api.post("/xmas/donate", { ...form, amount, origin_url: window.location.origin });
      window.location.href = r.data.checkout_url;
    } catch (err) {
      toast.error(err.response?.data?.detail || "Nu s-a putut iniția donația.");
      setLoading(false);
    }
  };

  return (
    <div className="grid lg:grid-cols-5 gap-6">
      <Card className="lg:col-span-3">
        <BackLink />
        <p className="text-xs font-bold tracking-[0.2em] text-[#22c55e] mb-2">CAMPANIE DE CRĂCIUN</p>
        <h1 className="font-display text-4xl md:text-5xl mb-3">Crăciun pentru Fiecare Familie</h1>
        <p className="text-white/75 leading-relaxed">
          Pentru multe familii, masa de Crăciun nu este o certitudine. Anul acesta, comunitatea Cartoonix se unește ca să schimbe asta.
          <strong className="text-white"> Toți banii strânși vor fi transformați în pachete cu alimente</strong> — făină, ulei, zahăr, conserve, dulciuri pentru copii și produse de bază —
          iar <strong className="text-white">Cartoonix se ocupă oficial de cumpărarea și livrarea lor</strong> direct la familiile nevoiașe.
        </p>
        <div className="grid sm:grid-cols-3 gap-3 mt-6">
          {[
            { icon: HeartHandshake, t: "100% pentru familii", d: "Fiecare leu ajunge în pachetele cu alimente." },
            { icon: Truck, t: "Livrare de către Cartoonix", d: "Echipa noastră duce pachetele din ușă în ușă." },
            { icon: ShieldCheck, t: "Transparență totală", d: "Publicăm suma strânsă și poze de la livrări." },
          ].map((b) => (
            <div key={b.t} className="rounded-2xl bg-white/[0.04] border border-white/10 p-4">
              <b.icon className="h-5 w-5 text-[#22c55e] mb-2" />
              <p className="font-semibold text-sm">{b.t}</p>
              <p className="text-xs text-white/55 mt-1">{b.d}</p>
            </div>
          ))}
        </div>
        <div className="mt-6 rounded-2xl bg-[#22c55e]/10 border border-[#22c55e]/30 p-4 text-sm text-white/80">
          🎁 <strong>Cu 50 RON</strong> pui pe masa unei familii un coș cu alimente de bază. <strong>Cu 100 RON</strong> adaugi și dulciuri și fructe pentru copii. Orice sumă contează!
        </div>
        {summary && (
          <div className="mt-6 flex items-center gap-6" data-testid="xmas-fund-summary">
            <div>
              <p className="text-xs text-white/50">Strânși până acum</p>
              <p className="font-display text-4xl text-[#22c55e]">{summary.total.toLocaleString("ro-RO")} RON</p>
            </div>
            <div className="flex items-center gap-2 text-white/60 text-sm"><Users className="h-4 w-4" /> {summary.count} donatori</div>
          </div>
        )}
      </Card>

      <Card className="lg:col-span-2 h-fit">
        {status === "paid" ? (
          <div className="text-center py-6" data-testid="xmas-donation-thanks">
            <p className="text-5xl mb-3">💚</p>
            <h2 className="font-display text-3xl mb-2">Îți mulțumim din suflet!</h2>
            <p className="text-white/60 mb-6">Donația ta a fost primită și va ajunge, sub formă de alimente, la o familie care are nevoie. Crăciun fericit!</p>
            <button onClick={() => { setParams({}); setStatus(null); }} className="px-6 py-3 rounded-full bg-white/10 hover:bg-white/15 font-semibold">Donează din nou</button>
          </div>
        ) : status === "checking" ? (
          <div className="text-center py-10 text-white/60"><Loader2 className="h-6 w-6 animate-spin mx-auto mb-3" /> Verificăm donația...</div>
        ) : (
          <form onSubmit={submit} className="space-y-4" data-testid="xmas-donate-form">
            <h2 className="font-display text-3xl">Donează acum</h2>
            {status === "pending" && <p className="text-xs text-[#ffcc00]">Plata este încă în procesare. Dacă ai plătit, donația va apărea în curând.</p>}
            <div>
              <label className="text-sm text-white/70 mb-1.5 block">Numele tău *</label>
              <input data-testid="xmas-donate-name" className={inputCls} value={form.name} maxLength={80} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Numele afișat pe donație" />
            </div>
            <div>
              <label className="text-sm text-white/70 mb-1.5 block">Suma (RON) *</label>
              <div className="grid grid-cols-4 gap-2 mb-2">
                {PRESETS.map((p) => (
                  <button type="button" key={p} data-testid={`xmas-donate-preset-${p}`} onClick={() => setForm({ ...form, amount: p })} className={`py-2 rounded-xl text-sm font-semibold border ${Number(form.amount) === p ? "bg-[#22c55e] border-[#22c55e] text-black" : "bg-white/5 border-white/10 hover:bg-white/10"}`}>{p}</button>
                ))}
              </div>
              <input data-testid="xmas-donate-amount" type="number" min={10} max={5000} step="1" className={inputCls} value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} />
              <p className="text-xs text-white/40 mt-1">Minim 10 RON.</p>
            </div>
            <div>
              <label className="text-sm text-white/70 mb-1.5 block">Mesaj (opțional)</label>
              <textarea data-testid="xmas-donate-message" className={`${inputCls} min-h-[80px]`} value={form.message} maxLength={1000} onChange={(e) => setForm({ ...form, message: e.target.value })} placeholder="Un gând bun pentru familii..." />
            </div>
            <button type="submit" disabled={loading} data-testid="xmas-donate-submit" className="w-full py-3.5 rounded-xl bg-[#22c55e] text-black hover:brightness-110 font-bold disabled:opacity-60 flex items-center justify-center gap-2">
              {loading && <Loader2 className="h-4 w-4 animate-spin" />} Donează {Number(form.amount) || 0} RON
            </button>
            <p className="text-[11px] text-white/40 text-center">Plata se face securizat prin Stripe.</p>
          </form>
        )}
      </Card>
    </div>
  );
};

// ---------- Advent ----------
const Advent = () => {
  return (
    <div>
      <BackLink />
      <div className="text-center mb-8">
        <h1 className="font-display text-5xl mb-2">Calendar Advent</h1>
        <p className="text-white/70">În fiecare zi până la Crăciun vei deschide o ușiță cu o surpriză.</p>
      </div>
      <AdventCalendar />
    </div>
  );
};

const Craciun = () => {
  const { section } = useParams();
  const navigate = useNavigate();
  useEffect(() => {
    if (section && !SECTIONS.some((s) => s.slug === section)) navigate("/craciun", { replace: true });
  }, [section, navigate]);
  const View = { schimb: LettersShop, scrisoare: SantaLetter, donatii: Fundraiser, advent: Advent }[section] || Hub;
  return (
    <div className="min-h-screen relative text-white bg-[#0a0a0a]">
      <div className="fixed inset-0 bg-cover bg-center" style={{ backgroundImage: `url("${CHAT_BG_CHRISTMAS}")` }} />
      <div className="fixed inset-0 bg-gradient-to-b from-black/50 to-transparent" />
      <NavBar />
      <div className={`relative z-10 max-w-6xl mx-auto px-4 pt-28 pb-16`} data-testid={`craciun-${section || "hub"}`}>
        <View />
      </div>
    </div>
  );
};

export default Craciun;
