import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Lock, Gift, Check, Loader2 } from "lucide-react";
import { Link } from "react-router-dom";
import { api, formatApiErrorDetail } from "@/lib/api";
import { useAuth } from "@/context/AuthContext";

const ADVENT_FRAME = "https://customer-assets-agu9un31.emergentagent.net/job_verifica-rapid-1--1u0cuodx/artifacts/b49527bf5327cc7d_Glossy%20Christmas%20Advent%20Calendar%20Frame.png";
const ADVENT_DAYS = Array.from({ length: 18 }, (_, i) => i + 7); // 7..24 decembrie
const SIDE_LINKS = [
  { to: "/spin", testid: "advent-link-spin", alt: "Mystery Box – folosește o cheie și descoperă o recompensă surpriză", img: "https://customer-assets-agu9un31.emergentagent.net/job_verifica-rapid-1--1u0cuodx/artifacts/545205ddc7f5af36_Mystery%20Box_%20Surpriz%C4%83%20de%20Cr%C4%83ciun.png" },
  { to: "/concursuri", testid: "advent-link-concursuri", alt: "Concursuri tematice de Crăciun", img: "https://customer-assets-agu9un31.emergentagent.net/job_verifica-rapid-1--1u0cuodx/artifacts/d9b844cf7205b0e1_Festive%20Themed%20Contests%20Banner.png" },
];
const XMAS_FONT = { fontFamily: "'Mountains of Christmas', cursive", fontWeight: 700 };

const AdventBox = ({ day, state, isToday, prizes, onClick }) => {
  const locked = state === "locked";
  const opened = state === "opened";
  const today = isToday;
  return (
    <button
      type="button"
      onClick={() => onClick(day, state)}
      data-testid={`advent-day-${day}`}
      data-state={state}
      aria-label={`Ziua ${day} decembrie${locked ? " (blocată)" : opened ? " (deschisă)" : ""}`}
      className={`group relative aspect-square rounded-2xl transition-transform duration-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-[#ec1c24] ${locked ? "cursor-not-allowed" : "hover:scale-105 hover:-rotate-1 active:scale-95"} ${today ? "advent-today z-10" : ""}`}
      style={{ containerType: "inline-size" }}
    >
      <img
        src={ADVENT_FRAME}
        alt=""
        draggable={false}
        className="absolute inset-0 w-full h-full object-contain drop-shadow-[0_6px_16px_rgba(0,0,0,0.5)] transition-[filter] duration-500"
      />

      {/* door area (covers the cream panel of the frame) */}
      <div className="absolute left-[20%] top-[25%] w-[61%] h-[48%]" style={{ perspective: "600px" }}>
        {/* what's behind the door */}
        <div className="absolute inset-0 rounded-[6%] bg-gradient-to-br from-[#7a0b10] via-[#b3121a] to-[#5a0609] shadow-[inset_0_4px_14px_rgba(0,0,0,0.6)] flex flex-col items-center justify-center">
          <Gift className="text-[#ffd54a] drop-shadow" style={{ width: "16cqw", height: "16cqw" }} />
          {opened && prizes?.length ? (
            <span className="text-[#ffe9a8] font-bold text-center leading-tight mt-[2cqw] px-[3cqw]" style={{ fontSize: "6.5cqw" }} data-testid={`advent-prize-${day}`}>
              {prizes.join(" + ")}
            </span>
          ) : (
            <span className="text-[#ffe9a8] leading-none mt-[2cqw]" style={{ ...XMAS_FONT, fontSize: "11cqw" }}>{day}</span>
          )}
        </div>
        {/* the door itself, hinged on the left */}
        <div
          className="absolute inset-0 rounded-[6%] overflow-hidden bg-gradient-to-br from-[#fff6e6] to-[#f7e1c4] border border-[#e9cfa9] flex items-center justify-center"
          style={{
            transformOrigin: "left center",
            transform: opened ? "rotateY(-108deg)" : "rotateY(0deg)",
            transition: "transform 1s cubic-bezier(.2,.8,.2,1)",
            boxShadow: opened ? "6px 0 14px rgba(0,0,0,0.45)" : "none",
          }}
        >
          <span
            className="leading-none select-none"
            style={{ opacity: opened ? 0 : 1, transition: "opacity .3s ease .2s", ...XMAS_FONT, fontSize: "30cqw", color: "#d0101a", textShadow: "0 2px 0 #fff, 0 3px 6px rgba(120,0,0,0.35)" }}
          >
            {day}
          </span>
          {today && !opened && <span className="advent-shimmer pointer-events-none absolute inset-0" />}
          {/* little door knob */}
          <span className="absolute right-[5%] top-1/2 -translate-y-1/2 rounded-full bg-gradient-to-br from-[#ffe27a] to-[#c8901a] shadow" style={{ width: "7cqw", height: "7cqw" }} />
        </div>
      </div>

      {locked && (
        <span className="absolute left-1/2 top-[66%] -translate-x-1/2 -translate-y-1/2 rounded-full bg-black/75 border border-white/25 flex items-center justify-center shadow-lg" style={{ width: "14cqw", height: "14cqw" }}>
          <Lock className="text-white" style={{ width: "7.5cqw", height: "7.5cqw" }} />
        </span>
      )}
      {opened && (
        <span className="absolute right-[8%] top-[18%] rounded-full bg-[#22c55e] border-2 border-white flex items-center justify-center shadow-lg" style={{ width: "15cqw", height: "15cqw" }} data-testid={`advent-opened-badge-${day}`}>
          <Check className="text-white" strokeWidth={3} style={{ width: "9cqw", height: "9cqw" }} />
        </span>
      )}
      {today && (
        <span className="absolute left-1/2 -translate-x-1/2 bottom-[-2%] px-2 py-0.5 rounded-full bg-[#ec1c24] text-white text-[10px] md:text-xs font-bold tracking-wide shadow-lg whitespace-nowrap">AZI</span>
      )}
    </button>
  );
};

export const AdventCalendar = () => {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const { setUser } = useAuth();

  useEffect(() => {
    api.get("/advent").then((r) => setData(r.data)).catch((e) => setError(formatApiErrorDetail(e.response?.data?.detail) || "Nu am putut încărca calendarul."));
  }, []);

  const stateOf = (day) => {
    if (!data) return "locked";
    if (data.opened.includes(day)) return "opened";
    if (!data.unlocked.includes(day)) return "locked";
    return data.today === day ? "today" : "available";
  };

  const onClick = async (day, state) => {
    if (state === "locked") {
      toast(`Ușița ${day} e încă încuiată`, { description: `Se deschide pe ${day} decembrie.` });
      return;
    }
    if (state === "opened") {
      const got = data.prizes?.[day] || [];
      toast(`${day} decembrie`, { description: got.length ? `Ai primit deja: ${got.join(" + ")}.` : "Ai deschis deja această ușiță." });
      return;
    }
    // optimistic: swing the door open right away
    setData((d) => ({ ...d, opened: [...d.opened, day] }));
    try {
      const { data: res } = await api.post(`/advent/${day}/open`);
      setData((d) => ({ ...d, prizes: { ...(d.prizes || {}), [day]: res.prizes || [] } }));
      if (res.user) setUser(res.user);
      toast.success(`Ai deschis ușița din ${day} decembrie!`, { description: `Ai primit: ${(res.prizes || []).join(" + ")}`, duration: 6000 });
    } catch (e) {
      setData((d) => ({ ...d, opened: d.opened.filter((x) => x !== day) }));
      toast.error(formatApiErrorDetail(e.response?.data?.detail) || "Nu am putut deschide ușița.");
    }
  };

  if (error) return <p className="text-center text-white/70" data-testid="advent-error">{error}</p>;
  if (!data) return <div className="flex justify-center py-16"><Loader2 className="h-8 w-8 animate-spin text-white/60" /></div>;

  return (
    <div>
      <div className="flex flex-col lg:flex-row gap-4 lg:items-center">
        <div className="flex-1 min-w-0 grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-3 md:gap-4" data-testid="advent-grid">
          {ADVENT_DAYS.map((day) => (
            <AdventBox key={day} day={day} state={stateOf(day)} isToday={data.today === day} prizes={data.prizes?.[day]} onClick={onClick} />
          ))}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-1 gap-3 md:gap-4 lg:w-[330px] shrink-0">
          {SIDE_LINKS.map((l) => (
            <Link key={l.to} to={l.to} data-testid={l.testid} className="block transition-transform duration-200 hover:scale-[1.03] hover:-rotate-1 active:scale-95">
              <img src={l.img} alt={l.alt} draggable={false} className="w-full h-auto drop-shadow-[0_6px_16px_rgba(0,0,0,0.5)]" />
            </Link>
          ))}
        </div>
      </div>
    </div>
  );
};
