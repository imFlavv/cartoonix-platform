import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Lock, Gift, Check, Loader2 } from "lucide-react";
import { api, formatApiErrorDetail } from "@/lib/api";

const ADVENT_FRAME = "https://customer-assets-agu9un31.emergentagent.net/job_verifica-rapid-1--1u0cuodx/artifacts/b49527bf5327cc7d_Glossy%20Christmas%20Advent%20Calendar%20Frame.png";
const ADVENT_DAYS = Array.from({ length: 18 }, (_, i) => i + 7); // 7..24 decembrie
const XMAS_FONT = { fontFamily: "'Mountains of Christmas', cursive", fontWeight: 700 };

const AdventBox = ({ day, state, isToday, onClick }) => {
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
        style={locked ? { filter: "grayscale(0.75) brightness(0.6)" } : undefined}
      />

      {/* door area (covers the cream panel of the frame) */}
      <div className="absolute left-[20%] top-[25%] w-[61%] h-[48%]" style={{ perspective: "600px" }}>
        {/* what's behind the door */}
        <div className="absolute inset-0 rounded-[6%] bg-gradient-to-br from-[#7a0b10] via-[#b3121a] to-[#5a0609] shadow-[inset_0_4px_14px_rgba(0,0,0,0.6)] flex flex-col items-center justify-center">
          <Gift className="text-[#ffd54a] drop-shadow" style={{ width: "22cqw", height: "22cqw" }} />
          <span className="text-[#ffe9a8] leading-none mt-[2cqw]" style={{ ...XMAS_FONT, fontSize: "11cqw" }}>{day}</span>
        </div>
        {/* the door itself, hinged on the left */}
        <div
          className="absolute inset-0 rounded-[6%] overflow-hidden bg-gradient-to-br from-[#fff6e6] to-[#f7e1c4] border border-[#e9cfa9] flex items-center justify-center"
          style={{
            transformOrigin: "left center",
            transform: opened ? "rotateY(-108deg)" : "rotateY(0deg)",
            transition: "transform 1s cubic-bezier(.2,.8,.2,1)",
            boxShadow: opened ? "6px 0 14px rgba(0,0,0,0.45)" : "none",
            filter: locked ? "grayscale(0.6) brightness(0.65)" : undefined,
          }}
        >
          <span
            className="leading-none select-none"
            style={{ opacity: opened ? 0 : 1, transition: "opacity .3s ease .2s", ...XMAS_FONT, fontSize: "30cqw", color: locked ? "#8a6a6a" : "#d0101a", textShadow: "0 2px 0 #fff, 0 3px 6px rgba(120,0,0,0.35)" }}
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
      toast(`${day} decembrie`, { description: "Ai deschis deja această ușiță. Surpriza vine în curând!" });
      return;
    }
    // optimistic: swing the door open right away
    setData((d) => ({ ...d, opened: [...d.opened, day] }));
    try {
      await api.post(`/advent/${day}/open`);
      toast.success(`Ai deschis ușița din ${day} decembrie!`, { description: "Surpriza acestei zile vine în curând!" });
    } catch (e) {
      setData((d) => ({ ...d, opened: d.opened.filter((x) => x !== day) }));
      toast.error(formatApiErrorDetail(e.response?.data?.detail) || "Nu am putut deschide ușița.");
    }
  };

  if (error) return <p className="text-center text-white/70" data-testid="advent-error">{error}</p>;
  if (!data) return <div className="flex justify-center py-16"><Loader2 className="h-8 w-8 animate-spin text-white/60" /></div>;

  const openedCount = data.opened.length;
  return (
    <div>
      <div className="max-w-md mx-auto mb-8" data-testid="advent-progress">
        <div className="flex justify-between text-sm text-white/80 mb-1.5">
          <span>Ușițe deschise</span>
          <span className="font-bold">{openedCount} / {ADVENT_DAYS.length}</span>
        </div>
        <div className="h-2.5 rounded-full bg-white/10 overflow-hidden">
          <div className="h-full rounded-full bg-gradient-to-r from-[#22c55e] to-[#ffcc00] transition-all duration-700" style={{ width: `${(openedCount / ADVENT_DAYS.length) * 100}%` }} />
        </div>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-3 md:gap-4" data-testid="advent-grid">
        {ADVENT_DAYS.map((day) => (
          <AdventBox key={day} day={day} state={stateOf(day)} isToday={data.today === day} onClick={onClick} />
        ))}
      </div>
    </div>
  );
};
