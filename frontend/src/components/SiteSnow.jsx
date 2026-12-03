import { useEffect, useState } from "react";

export const SNOW_KEY = "cx_snow_off";
export const SNOW_EVENT = "cx-snow-change";

export const isSnowEnabled = () => localStorage.getItem(SNOW_KEY) !== "1";
export const setSnowEnabled = (on) => {
  if (on) localStorage.removeItem(SNOW_KEY);
  else localStorage.setItem(SNOW_KEY, "1");
  window.dispatchEvent(new Event(SNOW_EVENT));
};

const FLAKES = [...Array(28)].map((_, i) => ({
  left: (i * 37 + 11) % 100,
  size: 6 + (i % 4) * 3,
  duration: 12 + (i % 6) * 3,
  delay: -((i * 1.9) % 18),
  drift: (i % 2 ? 1 : -1) * (15 + (i % 3) * 10),
  opacity: 0.25 + (i % 4) * 0.1,
}));

export const SiteSnow = () => {
  const [on, setOn] = useState(isSnowEnabled);

  useEffect(() => {
    const sync = () => setOn(isSnowEnabled());
    window.addEventListener(SNOW_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(SNOW_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  if (!on) return null;

  return (
    <div data-testid="site-snow" aria-hidden="true" className="cx-site-snow fixed inset-0 z-[45] pointer-events-none overflow-hidden">
      {FLAKES.map((f, i) => (
        <span
          key={i}
          className="cx-snowflake absolute text-white select-none"
          style={{
            left: `${f.left}%`,
            fontSize: f.size,
            opacity: f.opacity,
            animationDuration: `${f.duration}s`,
            animationDelay: `${f.delay}s`,
            "--cx-drift": `${f.drift}px`,
          }}
        >
          ❄
        </span>
      ))}
    </div>
  );
};

export default SiteSnow;
