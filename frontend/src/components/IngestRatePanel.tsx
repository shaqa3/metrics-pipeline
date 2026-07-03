import type { Snapshot } from "../types";

/** Live ingest throughput: a per-second bar sparkline over the last 60s. */
export function IngestRatePanel({ snap }: { snap: Snapshot | null }) {
  const series = snap?.ingest_series ?? [];
  const W = 320;
  const H = 90;
  const n = Math.max(series.length, 1);
  const barW = W / n;
  const max = Math.max(1, ...series.map((s) => s.count));
  const ing = snap?.ingest;

  return (
    <div className="panel">
      <h2>Ingest throughput · last 60s</h2>
      <svg className="chart" viewBox={`0 0 ${W} ${H}`} style={{ height: H }} preserveAspectRatio="none">
        {series.map((s, i) => {
          const h = (s.count / max) * (H - 6);
          return (
            <rect
              key={i}
              x={i * barW + 0.5}
              y={H - h}
              width={Math.max(1, barW - 1)}
              height={h}
              fill="var(--accent)"
              rx={1}
            />
          );
        })}
        <line x1={0} y1={H - 0.5} x2={W} y2={H - 0.5} stroke="var(--border)" />
      </svg>
      <div className="mini-metrics">
        <div>
          <div className="mm-num">{ing ? fmt(ing.received) : "—"}</div>
          <div className="mm-name">received</div>
        </div>
        <div>
          <div className="mm-num">{ing ? fmt(ing.accepted) : "—"}</div>
          <div className="mm-name">accepted</div>
        </div>
        <div>
          <div className="mm-num">{ing ? fmt(ing.flush_batches) : "—"}</div>
          <div className="mm-name">flushes</div>
        </div>
        <div>
          <div className="mm-num">{ing ? `${ing.queue_depth}` : "—"}</div>
          <div className="mm-name">queued</div>
        </div>
      </div>
    </div>
  );
}

function fmt(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}
