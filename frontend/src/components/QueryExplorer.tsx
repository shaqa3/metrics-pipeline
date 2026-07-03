import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { MetricInfo, QueryResult } from "../types";
import { LineChart, SERIES_COLORS, type ChartSeries } from "./LineChart";

const AGGS = ["avg", "sum", "count", "min", "max", "rate", "p50", "p90", "p95", "p99"];
const RANGES: { label: string; seconds: number; step: number }[] = [
  { label: "5m", seconds: 300, step: 5 },
  { label: "15m", seconds: 900, step: 10 },
  { label: "1h", seconds: 3600, step: 30 },
  { label: "6h", seconds: 21600, step: 300 },
  { label: "24h", seconds: 86400, step: 900 },
];

interface Props {
  metrics: MetricInfo[];
}

/**
 * Interactive query builder + chart. Picks a metric/agg/range/group-by, calls
 * `/api/query`, and renders the returned series. Auto-refreshes so recent
 * windows stay live. The `source` badge shows whether the answer came from raw
 * points or downsampled rollups.
 */
export function QueryExplorer({ metrics }: Props) {
  const [metric, setMetric] = useState("http.request.latency_ms");
  const [agg, setAgg] = useState("p95");
  const [rangeIdx, setRangeIdx] = useState(1);
  const [groupBy, setGroupBy] = useState("service");
  const [filters, setFilters] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const selected = metrics.find((m) => m.name === metric);
  const tagKeys = selected?.tag_keys ?? [];

  const run = useCallback(async () => {
    const range = RANGES[rangeIdx];
    const now = Date.now() / 1000;
    setLoading(true);
    try {
      const res = await api.query({
        metric,
        agg,
        step: range.step,
        from: now - range.seconds,
        to: now,
        group_by: groupBy || undefined,
        filters: filters || undefined,
      });
      setResult(res);
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [metric, agg, rangeIdx, groupBy, filters]);

  // Fetch on control change, and poll while looking at a recent range.
  useEffect(() => {
    run();
    const range = RANGES[rangeIdx];
    if (range.seconds > 3600) return; // don't auto-refresh long historical views
    const id = setInterval(run, 3000);
    return () => clearInterval(id);
  }, [run, rangeIdx]);

  // If the current group_by tag isn't valid for the metric, clear it.
  useEffect(() => {
    if (groupBy && tagKeys.length && !tagKeys.includes(groupBy)) setGroupBy("");
  }, [metric]); // eslint-disable-line react-hooks/exhaustive-deps

  const chartSeries: ChartSeries[] = (result?.series ?? []).map((s, i) => ({
    label: s.group === "__all__" ? metric : s.group,
    color: SERIES_COLORS[i % SERIES_COLORS.length],
    points: s.points,
  }));

  const isLatency = metric.includes("latency") || metric.includes("ms");
  const fmt = (v: number) => (isLatency ? `${v.toFixed(0)}ms` : v.toFixed(1));

  return (
    <div className="panel query">
      <div className="query-controls">
        <div className="field">
          <label>Metric</label>
          <select value={metric} onChange={(e) => setMetric(e.target.value)}>
            {metrics.length === 0 && <option value={metric}>{metric}</option>}
            {metrics.map((m) => (
              <option key={m.name} value={m.name}>
                {m.name} ({m.cardinality})
              </option>
            ))}
          </select>
        </div>
        <div className="field narrow">
          <label>Aggregation</label>
          <select value={agg} onChange={(e) => setAgg(e.target.value)}>
            {AGGS.map((a) => (
              <option key={a} value={a}>{a}</option>
            ))}
          </select>
        </div>
        <div className="field narrow">
          <label>Group by</label>
          <select value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
            <option value="">— none —</option>
            {tagKeys.map((k) => (
              <option key={k} value={k}>{k}</option>
            ))}
          </select>
        </div>
        <div className="field">
          <label>Filters (k:v,k2:v2)</label>
          <input value={filters} onChange={(e) => setFilters(e.target.value)} placeholder="status:500" />
        </div>
      </div>

      <div className="query-sub">
        <div className="range-tabs">
          {RANGES.map((r, i) => (
            <button key={r.label} className={i === rangeIdx ? "active" : ""} onClick={() => setRangeIdx(i)}>
              {r.label}
            </button>
          ))}
        </div>
        <div style={{ flex: 1 }} />
        {result && (
          <span className={`source-badge ${result.source}`}>
            {result.source} · {result.series_count} series · step {result.step}s
          </span>
        )}
        {loading && <span className="dim">↻</span>}
      </div>

      {error && <div className="error-banner">{error}</div>}
      {result?.note && <div className="note-banner">{result.note}</div>}

      {chartSeries.length ? (
        <LineChart series={chartSeries} valueFmt={fmt} />
      ) : (
        <div className="empty">No data for this query. Try seeding history or starting the demo.</div>
      )}

      {chartSeries.length > 0 && (
        <div className="chart-legend">
          {chartSeries.map((s) => (
            <span key={s.label}>
              <i className="swatch" style={{ background: s.color }} /> {s.label}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
