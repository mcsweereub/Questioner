import { useEffect, useRef, useState } from "react";

export interface Pt {
  id: number;
  y: number | null;
  label: string; // the x label (a date)
  title: string; // shown in the tooltip
}

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T | null>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.floor(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** One series over sessions: 2px line, 8px markers with a surface ring, recessive grid, crosshair + tooltip.
 *  The series colour is the space's (--sp); text stays in text inks. Gaps (null) break the line. */
export function LineChart({ points, min, max, ticks, height = 180, format = (v) => String(v), unit = "", onPick, label }: {
  points: Pt[];
  min: number;
  max: number;
  ticks: number[];
  height?: number;
  format?: (v: number) => string;
  unit?: string;
  onPick?: (id: number) => void;
  label: string;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const pad = { l: 34, r: 12, t: 10, b: 24 };
  const w = Math.max(width, 120);
  const iw = w - pad.l - pad.r;
  const ih = height - pad.t - pad.b;
  const n = points.length;
  const x = (i: number) => pad.l + (n <= 1 ? iw / 2 : (i * iw) / (n - 1));
  const y = (v: number) => pad.t + ih - ((v - min) / (max - min || 1)) * ih;

  // Line segments between consecutive known values.
  const segs: string[] = [];
  let cur = "";
  points.forEach((p, i) => {
    if (p.y == null) {
      if (cur) segs.push(cur);
      cur = "";
    } else cur += `${cur ? "L" : "M"}${x(i).toFixed(1)},${y(p.y).toFixed(1)}`;
  });
  if (cur) segs.push(cur);

  // At most ~6 x labels, always the first and last.
  const every = Math.max(1, Math.ceil(n / 6));
  const showX = (i: number) => i === 0 || i === n - 1 || (i % every === 0 && n - 1 - i >= every / 2);

  const nearest = (clientX: number, rect: DOMRect) => {
    const px = clientX - rect.left;
    let best = 0;
    for (let i = 1; i < n; i++) if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i;
    return best;
  };
  const hp = hover != null ? points[hover] : null;

  return (
    <div ref={ref} className="qst-chart" style={{ height }}>
      {width > 0 && (
        <svg
          width={w}
          height={height}
          role="img"
          aria-label={label}
          onPointerMove={(e) => n && setHover(nearest(e.clientX, e.currentTarget.getBoundingClientRect()))}
          onPointerLeave={() => setHover(null)}
          onClick={() => hp && onPick?.(hp.id)}
          style={{ cursor: onPick && hp ? "pointer" : "default" }}
        >
          {ticks.map((t) => (
            <g key={t}>
              <line x1={pad.l} x2={w - pad.r} y1={y(t)} y2={y(t)} className="qst-chart-grid" />
              <text x={pad.l - 6} y={y(t)} className="qst-chart-tick" textAnchor="end" dominantBaseline="middle">
                {format(t)}
              </text>
            </g>
          ))}
          {points.map((p, i) =>
            showX(i) ? (
              <text key={p.id} x={x(i)} y={height - 6} className="qst-chart-tick" textAnchor={n === 1 ? "middle" : i === 0 ? "start" : i === n - 1 ? "end" : "middle"}>
                {p.label}
              </text>
            ) : null,
          )}
          {hp && <line x1={x(hover!)} x2={x(hover!)} y1={pad.t} y2={pad.t + ih} className="qst-chart-cross" />}
          {segs.map((d, i) => (
            <path key={i} d={d} className="qst-chart-line" />
          ))}
          {points.map((p, i) => (p.y == null ? null : <circle key={p.id} cx={x(i)} cy={y(p.y)} r={hover === i ? 5 : 4} className="qst-chart-dot" />))}
        </svg>
      )}
      {hp && width > 0 && (
        <div className="qst-chart-tip" style={{ left: Math.min(Math.max(x(hover!), 70), w - 70), top: hp.y == null ? pad.t : y(hp.y) }} role="status">
          <strong>{hp.y == null ? "—" : `${format(hp.y)}${unit}`}</strong>
          <span>{hp.title}</span>
          <span className="qst-muted">{hp.label}</span>
        </div>
      )}
    </div>
  );
}
