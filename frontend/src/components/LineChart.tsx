import { useMemo, useState } from "react";
import type { QueryPoint } from "../types";

export interface ChartSeries {
  label: string;
  color: string;
  points: QueryPoint[];
}

interface Props {
  series: ChartSeries[];
  height?: number;
  valueFmt?: (v: number) => string;
}

// A palette of accessible, distinguishable line colors (matches the dark theme).
export const SERIES_COLORS = [
  "#5b8cff", "#3ecf8e", "#e0a23c", "#ef5f6b",
  "#a77bff", "#38bdf8", "#f472b6", "#84cc16",
];

const W = 720;
const PAD = { top: 12, right: 12, bottom: 22, left: 44 };

/**
 * Multi-series time-series line chart drawn as inline SVG — no chart library.
 * Nulls (buckets with no data) break the line into segments rather than
 * connecting across gaps. Hovering shows a crosshair + per-series values.
 */
export function LineChart({ series, height = 240, valueFmt = (v) => v.toFixed(1) }: Props) {
  const H = height;
  const [hoverX, setHoverX] = useState<number | null>(null);

  const { xs, yMin, yMax, tMin, tMax } = useMemo(() => {
    const all = series.flatMap((s) => s.points);
    const vals = all.map((p) => p.v).filter((v): v is number => v !== null);
    const times = all.map((p) => p.t);
    let lo = vals.length ? Math.min(...vals) : 0;
    let hi = vals.length ? Math.max(...vals) : 1;
    if (lo === hi) {
      lo -= 1;
      hi += 1;
    }
    const pad = (hi - lo) * 0.08;
    return {
      xs: all,
      yMin: lo - pad,
      yMax: hi + pad,
      tMin: times.length ? Math.min(...times) : 0,
      tMax: times.length ? Math.max(...times) : 1,
    };
  }, [series]);

  const plotW = W - PAD.left - PAD.right;
  const plotH = H - PAD.top - PAD.bottom;
  const sx = (t: number) => PAD.left + (tMax === tMin ? 0 : ((t - tMin) / (tMax - tMin)) * plotW);
  const sy = (v: number) => PAD.top + (1 - (v - yMin) / (yMax - yMin)) * plotH;

  const pathFor = (pts: QueryPoint[]) => {
    let d = "";
    let pen = false;
    for (const p of pts) {
      if (p.v === null) {
        pen = false;
        continue;
      }
      d += `${pen ? "L" : "M"}${sx(p.t).toFixed(1)},${sy(p.v).toFixed(1)} `;
      pen = true;
    }
    return d.trim();
  };

  // Y gridlines / ticks.
  const ticks = 4;
  const yTicks = Array.from({ length: ticks + 1 }, (_, i) => yMin + ((yMax - yMin) * i) / ticks);

  // Nearest bucket time to the cursor, for the tooltip.
  const times = useMemo(() => Array.from(new Set(xs.map((p) => p.t))).sort((a, b) => a - b), [xs]);
  const hoverT =
    hoverX !== null && times.length
      ? times.reduce((best, t) => (Math.abs(sx(t) - hoverX) < Math.abs(sx(best) - hoverX) ? t : best), times[0])
      : null;

  const fmtTime = (t: number) => {
    const d = new Date(t * 1000);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  };

  return (
    <div className="linechart">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className="chart"
        style={{ height: H }}
        preserveAspectRatio="none"
        onMouseMove={(e) => {
          const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          setHoverX(((e.clientX - rect.left) / rect.width) * W);
        }}
        onMouseLeave={() => setHoverX(null)}
      >
        {yTicks.map((v, i) => (
          <g key={i}>
            <line x1={PAD.left} y1={sy(v)} x2={W - PAD.right} y2={sy(v)} stroke="var(--border)" strokeWidth={1} />
            <text x={PAD.left - 6} y={sy(v) + 3} textAnchor="end" fontSize={10} fill="var(--muted)">
              {valueFmt(v)}
            </text>
          </g>
        ))}

        {hoverT !== null && (
          <line x1={sx(hoverT)} y1={PAD.top} x2={sx(hoverT)} y2={H - PAD.bottom} stroke="var(--accent)" strokeWidth={1} strokeDasharray="3 3" opacity={0.6} />
        )}

        {series.map((s) => (
          <path key={s.label} d={pathFor(s.points)} fill="none" stroke={s.color} strokeWidth={1.75} strokeLinejoin="round" />
        ))}

        {hoverT !== null &&
          series.map((s) => {
            const p = s.points.find((pt) => pt.t === hoverT);
            if (!p || p.v === null) return null;
            return <circle key={s.label} cx={sx(hoverT)} cy={sy(p.v)} r={3} fill={s.color} />;
          })}

        <text x={PAD.left} y={H - 6} fontSize={10} fill="var(--muted)">{fmtTime(tMin)}</text>
        <text x={W - PAD.right} y={H - 6} textAnchor="end" fontSize={10} fill="var(--muted)">{fmtTime(tMax)}</text>
      </svg>

      {hoverT !== null && (
        <div className="chart-tip">
          <div className="tip-time">{fmtTime(hoverT)}</div>
          {series.map((s) => {
            const p = s.points.find((pt) => pt.t === hoverT);
            return (
              <div key={s.label} className="tip-row">
                <i className="swatch" style={{ background: s.color }} />
                <span className="tip-label">{s.label}</span>
                <span className="tip-val">{p && p.v !== null ? valueFmt(p.v) : "—"}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
