import type { Snapshot } from "../types";

/** Top KPI row: ingest health + storage cardinality + alert state. */
export function StatCards({ snap }: { snap: Snapshot | null }) {
  const ing = snap?.ingest;
  const fill = ing?.queue_fill_pct ?? 0;
  const cards = [
    { name: "Ingest rate", value: ing ? `${ing.ingest_rate_1s}/s` : "—", cls: "accent" },
    { name: "Points stored", value: fmtNum(ing?.flushed_points ?? 0), cls: "completed" },
    { name: "Series (cardinality)", value: fmtNum(snap?.cardinality ?? 0), cls: "scheduled" },
    {
      name: "Dropped (shed)",
      value: fmtNum(ing?.dropped ?? 0),
      cls: (ing?.dropped ?? 0) > 0 ? "dead" : "muted",
    },
    {
      name: "Queue fill",
      value: `${fill.toFixed(0)}%`,
      cls: fill > 80 ? "dead" : fill > 40 ? "retrying" : "muted",
    },
    {
      name: "Firing alerts",
      value: String(snap?.alerts_summary.firing ?? 0),
      cls: (snap?.alerts_summary.firing ?? 0) > 0 ? "dead" : "muted",
    },
  ];
  return (
    <div className="stats">
      {cards.map((c) => (
        <div key={c.name} className={`stat ${c.cls}`}>
          <div className="num">{c.value}</div>
          <div className="name">{c.name}</div>
        </div>
      ))}
    </div>
  );
}

function fmtNum(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}
