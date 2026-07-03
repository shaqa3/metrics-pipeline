import { useEffect, useState } from "react";
import { api, type AlertRuleBody } from "../api";
import type { AlertEvent, AlertRule, MetricInfo } from "../types";

interface Props {
  rules: AlertRule[];
  metrics: MetricInfo[];
}

const AGGS = ["avg", "rate", "count", "sum", "min", "max", "p50", "p95", "p99"];
const CMPS = [">", ">=", "<", "<="];

const BLANK: AlertRuleBody = {
  name: "",
  metric: "http.request.latency_ms",
  tag_filters: {},
  agg: "p95",
  comparator: ">",
  threshold: 300,
  window_seconds: 60,
  for_seconds: 0,
  enabled: true,
};

/** Alert rules with live state, a create form, and the firing/resolve history. */
export function AlertsPanel({ rules, metrics }: Props) {
  const [form, setForm] = useState<AlertRuleBody>(BLANK);
  const [filtersRaw, setFiltersRaw] = useState("");
  const [history, setHistory] = useState<AlertEvent[]>([]);
  const [busy, setBusy] = useState(false);

  const refreshHistory = () => api.alertHistory(20).then(setHistory).catch(() => {});
  useEffect(() => {
    refreshHistory();
    const id = setInterval(refreshHistory, 4000);
    return () => clearInterval(id);
  }, []);

  const create = async () => {
    setBusy(true);
    try {
      const tag_filters: Record<string, string> = {};
      for (const pair of filtersRaw.split(",")) {
        const [k, v] = pair.split(":");
        if (k?.trim() && v?.trim()) tag_filters[k.trim()] = v.trim();
      }
      await api.createAlert({ ...form, tag_filters });
      setForm(BLANK);
      setFiltersRaw("");
    } finally {
      setBusy(false);
    }
  };

  const nameOf = (id: string) => rules.find((r) => r.id === id)?.name ?? id;

  return (
    <div className="panel">
      <h2>Alert rules · {rules.filter((r) => r.state === "firing").length} firing</h2>

      <div className="rules">
        {rules.map((r) => (
          <div key={r.id} className={`rule ${r.state}`}>
            <span className={`badge ${r.state}`}>{r.state}</span>
            <div className="rule-body">
              <div className="rule-name">{r.name}</div>
              <div className="rule-expr">
                {r.agg}({r.metric}
                {Object.keys(r.tag_filters).length
                  ? ` ${Object.entries(r.tag_filters).map(([k, v]) => `${k}=${v}`).join(",")}`
                  : ""}
                ) {r.comparator} {r.threshold} · {r.window_seconds}s
                {r.for_seconds ? ` for ${r.for_seconds}s` : ""}
              </div>
            </div>
            <div className="rule-val">
              {r.current_value === null ? "—" : r.current_value.toFixed(1)}
            </div>
            <button className="icon danger" title="Delete rule" onClick={() => api.deleteAlert(r.id)}>
              ✕
            </button>
          </div>
        ))}
        {rules.length === 0 && <div className="empty">No rules yet.</div>}
      </div>

      <details className="new-rule">
        <summary>+ New rule</summary>
        <div className="rule-form">
          <div className="field">
            <label>Name</label>
            <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="High latency" />
          </div>
          <div className="field">
            <label>Metric</label>
            <select value={form.metric} onChange={(e) => setForm({ ...form, metric: e.target.value })}>
              {metrics.map((m) => (
                <option key={m.name} value={m.name}>{m.name}</option>
              ))}
              {!metrics.some((m) => m.name === form.metric) && <option value={form.metric}>{form.metric}</option>}
            </select>
          </div>
          <div className="field narrow">
            <label>Agg</label>
            <select value={form.agg} onChange={(e) => setForm({ ...form, agg: e.target.value })}>
              {AGGS.map((a) => <option key={a}>{a}</option>)}
            </select>
          </div>
          <div className="field tiny">
            <label>Cmp</label>
            <select value={form.comparator} onChange={(e) => setForm({ ...form, comparator: e.target.value })}>
              {CMPS.map((c) => <option key={c}>{c}</option>)}
            </select>
          </div>
          <div className="field tiny">
            <label>Threshold</label>
            <input type="number" value={form.threshold} onChange={(e) => setForm({ ...form, threshold: Number(e.target.value) })} />
          </div>
          <div className="field narrow">
            <label>Filters</label>
            <input value={filtersRaw} onChange={(e) => setFiltersRaw(e.target.value)} placeholder="service:api" />
          </div>
          <div className="field tiny">
            <label>Window s</label>
            <input type="number" value={form.window_seconds} onChange={(e) => setForm({ ...form, window_seconds: Number(e.target.value) })} />
          </div>
          <div className="field tiny">
            <label>For s</label>
            <input type="number" value={form.for_seconds} onChange={(e) => setForm({ ...form, for_seconds: Number(e.target.value) })} />
          </div>
          <button className="primary" disabled={busy || !form.name} onClick={create}>Add</button>
        </div>
      </details>

      <h2 style={{ marginTop: 18 }}>Recent firings</h2>
      <div className="history">
        {history.map((h) => (
          <div key={h.id} className="hist-row">
            <span className={`badge ${h.state === "firing" ? "firing" : "ok"}`}>{h.state}</span>
            <span className="hist-name">{nameOf(h.rule_id)}</span>
            <span className="hist-val">{h.value === null ? "" : h.value.toFixed(1)}</span>
            <span className="hist-time">{new Date(h.ts * 1000).toLocaleTimeString()}</span>
          </div>
        ))}
        {history.length === 0 && <div className="empty">No firings yet.</div>}
      </div>
    </div>
  );
}
