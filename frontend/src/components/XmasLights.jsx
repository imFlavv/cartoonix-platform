import { useEffect, useRef, useState } from "react";

const COLORS = ["#ff3b3b", "#ffd23f", "#3bd16f", "#3ba7ff", "#ff7ad9"];

// Quadratic bezier point
const qPoint = (p0, c, p1, t) => ({
  x: (1 - t) * (1 - t) * p0.x + 2 * (1 - t) * t * c.x + t * t * p1.x,
  y: (1 - t) * (1 - t) * p0.y + 2 * (1 - t) * t * c.y + t * t * p1.y,
});

const build = (width) => {
  const segs = [];
  let x = 0;
  let i = 0;
  while (x < width) {
    const len = Math.min(110 + ((i * 37) % 70), width - x);
    segs.push({ x0: x, x1: x + len, sag: 30 + ((i * 23) % 36) });
    x += len;
    i += 1;
  }
  let d = "M0,2";
  const bulbs = [];
  segs.forEach((s, si) => {
    const p0 = { x: s.x0, y: 2 };
    const p1 = { x: s.x1, y: 2 };
    const c = { x: (s.x0 + s.x1) / 2, y: s.sag };
    d += ` Q${c.x},${c.y} ${p1.x},${p1.y}`;
    const n = Math.max(1, Math.round((s.x1 - s.x0) / 32));
    for (let k = 1; k <= n; k++) {
      const pt = qPoint(p0, c, p1, k / (n + 1));
      bulbs.push({ x: pt.x, y: pt.y, color: COLORS[(si * 3 + k) % COLORS.length], delay: ((si * 7 + k * 3) % 10) * 0.18 });
    }
  });
  return { d, bulbs };
};

export const XmasLights = () => {
  const ref = useRef(null);
  const [data, setData] = useState({ d: "", bulbs: [] });

  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const update = () => setData(build(el.clientWidth));
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  return (
    <div ref={ref} className="xmas-lights" aria-hidden="true" data-testid="xmas-lights">
      <svg className="xmas-wire" width="100%" height="100%">
        <path className="xmas-wire-line" d={data.d} />
      </svg>
      {data.bulbs.map((b, i) => (
        <span
          key={i}
          className="xmas-bulb"
          style={{ left: b.x, top: b.y, "--bulb": b.color, animationDelay: `${b.delay}s` }}
        />
      ))}
    </div>
  );
};

export default XmasLights;
