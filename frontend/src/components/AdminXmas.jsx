import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { toast } from "sonner";
import { Mail, HeartHandshake, Search } from "lucide-react";

const fmt = (iso) => (iso ? new Date(iso).toLocaleString("ro-RO") : "");

export const AdminXmas = () => {
  const [view, setView] = useState("letters");
  const [letters, setLetters] = useState([]);
  const [don, setDon] = useState({ donations: [], total_paid: 0 });
  const [q, setQ] = useState("");

  const load = () => {
    api.get("/admin/xmas/letters").then((r) => setLetters(r.data || [])).catch(() => {});
    api.get("/admin/xmas/donations").then((r) => setDon(r.data || { donations: [], total_paid: 0 })).catch(() => {});
  };
  useEffect(() => { load(); }, []);

  const toggleRead = async (id) => {
    try {
      const r = await api.post(`/admin/xmas/letters/${id}/read`);
      setLetters((ls) => ls.map((l) => (l.id === id ? { ...l, read: r.data.read } : l)));
    } catch { toast.error("Eroare"); }
  };

  const ql = q.trim().toLowerCase();
  const fl = !ql ? letters : letters.filter((l) => [l.name, l.wish, l.notes, l.user_name, l.user_email].some((x) => (x || "").toLowerCase().includes(ql)));
  const fd = !ql ? don.donations : don.donations.filter((d) => [d.name, d.message, d.user_name, d.user_email].some((x) => (x || "").toLowerCase().includes(ql)));
  const unread = letters.filter((l) => !l.read).length;

  return (
    <div className="bg-[#0f0f0f] border border-white/10 rounded-2xl p-6" data-testid="admin-xmas">
      <div className="flex flex-wrap items-center gap-2 mb-5">
        <button data-testid="admin-xmas-letters-btn" onClick={() => setView("letters")} className={`px-4 py-2 rounded-xl text-sm font-semibold flex items-center gap-2 ${view === "letters" ? "bg-[#ec1c24]" : "bg-white/5 hover:bg-white/10"}`}>
          <Mail className="h-4 w-4" /> Scrisori către Moș ({letters.length}{unread ? ` · ${unread} noi` : ""})
        </button>
        <button data-testid="admin-xmas-donations-btn" onClick={() => setView("donations")} className={`px-4 py-2 rounded-xl text-sm font-semibold flex items-center gap-2 ${view === "donations" ? "bg-[#22c55e] text-black" : "bg-white/5 hover:bg-white/10"}`}>
          <HeartHandshake className="h-4 w-4" /> Donații familii ({don.total_paid} RON strânși)
        </button>
        <div className="relative ml-auto w-full sm:w-72">
          <Search className="h-4 w-4 text-white/40 absolute left-3 top-1/2 -translate-y-1/2" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Caută..." className="w-full h-10 pl-9 pr-3 rounded-xl bg-white/5 border border-white/10 text-sm focus:outline-none" />
        </div>
      </div>

      {view === "letters" ? (
        fl.length === 0 ? <p className="text-white/40 text-sm py-8 text-center">Nicio scrisoare încă.</p> : (
          <div className="grid md:grid-cols-2 gap-4">
            {fl.map((l) => (
              <div key={l.id} data-testid={`admin-letter-${l.id}`} className={`rounded-2xl border p-4 ${l.read ? "border-white/10 bg-white/[0.02]" : "border-[#ec1c24]/40 bg-[#ec1c24]/5"}`}>
                <div className="flex items-start justify-between gap-3 mb-2">
                  <div>
                    <p className="font-bold">{l.name}</p>
                    <p className="text-xs text-white/40">{l.user_name} · {l.user_email} · {fmt(l.created_at)}</p>
                  </div>
                  <button onClick={() => toggleRead(l.id)} className="text-xs px-3 py-1 rounded-full bg-white/10 hover:bg-white/15 shrink-0">{l.read ? "Marchează necitită" : "Marchează citită"}</button>
                </div>
                <p className="text-xs text-white/50 mt-2">Ce își dorește:</p>
                <p className="text-sm whitespace-pre-wrap">{l.wish}</p>
                {l.notes && (<><p className="text-xs text-white/50 mt-2">Alte precizări:</p><p className="text-sm whitespace-pre-wrap text-white/80">{l.notes}</p></>)}
              </div>
            ))}
          </div>
        )
      ) : (
        fd.length === 0 ? <p className="text-white/40 text-sm py-8 text-center">Nicio donație încă.</p> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-white/40 text-xs uppercase">
                  <th className="py-2 pr-3">Nume</th><th className="py-2 pr-3">Sumă</th><th className="py-2 pr-3">Mesaj</th><th className="py-2 pr-3">Cont</th><th className="py-2 pr-3">Data</th><th className="py-2 pr-3">Status</th>
                </tr>
              </thead>
              <tbody>
                {fd.map((d) => (
                  <tr key={d.id} className="border-t border-white/5" data-testid={`admin-xmas-donation-${d.id}`}>
                    <td className="py-2.5 pr-3 font-semibold">{d.name}</td>
                    <td className="py-2.5 pr-3">{d.amount} {(d.currency || "ron").toUpperCase()}</td>
                    <td className="py-2.5 pr-3 text-white/70 max-w-xs whitespace-pre-wrap">{d.message || "—"}</td>
                    <td className="py-2.5 pr-3 text-xs text-white/50">{d.user_name} · {d.user_email}</td>
                    <td className="py-2.5 pr-3 text-xs text-white/50">{fmt(d.created_at)}</td>
                    <td className="py-2.5 pr-3">{d.status === "paid" ? <span className="text-[#22c55e] font-semibold">Plătită</span> : <span className="text-white/40">Neplătită</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}
    </div>
  );
};

export default AdminXmas;
