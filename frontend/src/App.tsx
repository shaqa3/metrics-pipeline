import { useEffect, useState } from "react";
import { api } from "./api";
import { useLive } from "./useLive";
import type { MetricInfo } from "./types";
import { StatCards } from "./components/StatCards";
import { QueryExplorer } from "./components/QueryExplorer";
import { IngestRatePanel } from "./components/IngestRatePanel";
import { AlertsPanel } from "./components/AlertsPanel";
import { IngestPlayground } from "./components/IngestPlayground";
import { LiveTail } from "./components/LiveTail";

export default function App() {
  const { snapshot, connected, transport } = useLive();
  const [metrics, setMetrics] = useState<MetricInfo[]>([]);
  const [seeding, setSeeding] = useState(false);

  // Keep the metric catalog fresh (drives the query + alert pickers).
  useEffect(() => {
    const load = () => api.metrics().then(setMetrics).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  const demoOn = snapshot?.demo.enabled ?? false;
  const incident = snapshot?.demo.incident_active ?? false;

  const seed = async () => {
    setSeeding(true);
    try {
      await api.seed(60);
      await api.metrics().then(setMetrics);
    } finally {
      setSeeding(false);
    }
  };

  const reset = async () => {
    if (!confirm("Delete all metrics, series, and alert history?")) return;
    await api.reset();
    setMetrics([]);
  };

  return (
    <div className="app">
      <header className="top">
        <h1>Metrics Pipeline</h1>
        <span className="subtitle">ingest · parse · store · query · alert</span>
        <div className="spacer" />

        {incident && <span className="incident-flag">● incident in progress</span>}

        <span className="live">
          <span className={`dot ${connected ? "pulse" : "paused"}`} />
          {connected ? (transport === "ws" ? "live" : "polling") : "reconnecting…"}
        </span>

        <button onClick={() => (demoOn ? api.stopDemo() : api.startDemo())}>
          {demoOn ? "⏸ Stop demo" : "▶ Start demo"}
        </button>
        <button onClick={seed} disabled={seeding}>{seeding ? "Seeding…" : "Backfill 1h"}</button>
        <button className="danger" onClick={reset}>Reset</button>
      </header>

      <StatCards snap={snapshot} />

      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <QueryExplorer metrics={metrics} />
        <div className="grid" style={{ gap: 16 }}>
          <IngestRatePanel snap={snapshot} />
          <AlertsPanel rules={snapshot?.alerts ?? []} metrics={metrics} />
        </div>
      </div>

      <div className="grid cols-2" style={{ marginTop: 16 }}>
        <LiveTail snap={snapshot} />
        <IngestPlayground />
      </div>

      <footer className="foot">
        <span>
          raw retention {fmtDuration(snapshot?.retention.raw_retention_seconds)} · rollup retention{" "}
          {fmtDuration(snapshot?.retention.rollup_retention_seconds)} · swept{" "}
          {snapshot?.retention.points_deleted_total ?? 0} points
        </span>
        <span className="spacer" />
        <a href="/api/health" target="_blank" rel="noreferrer">/api/health</a>
      </footer>
    </div>
  );
}

function fmtDuration(s?: number): string {
  if (!s) return "—";
  if (s >= 86400) return `${Math.round(s / 86400)}d`;
  if (s >= 3600) return `${Math.round(s / 3600)}h`;
  if (s >= 60) return `${Math.round(s / 60)}m`;
  return `${s}s`;
}
