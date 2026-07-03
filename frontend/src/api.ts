import type { AlertEvent, AlertRule, MetricInfo, QueryResult } from "./types";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { "content-type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* non-JSON error body */
    }
    throw new Error(detail);
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export interface AlertRuleBody {
  name: string;
  metric: string;
  tag_filters: Record<string, string>;
  agg: string;
  comparator: string;
  threshold: number;
  window_seconds: number;
  for_seconds: number;
  enabled: boolean;
}

export interface QueryParams {
  metric: string;
  agg: string;
  step: number;
  from: number;
  to: number;
  group_by?: string;
  filters?: string;
}

/** Ingest a raw body in the given wire format. Returns the parse/accept result. */
export interface IngestResult {
  parsed: number;
  accepted: number;
  dropped: number;
}

export const api = {
  metrics: () => req<{ metrics: MetricInfo[] }>("/metrics").then((r) => r.metrics),

  query: (p: QueryParams) => {
    const qs = new URLSearchParams({
      metric: p.metric,
      agg: p.agg,
      step: String(p.step),
      from: String(p.from),
      to: String(p.to),
      ...(p.group_by ? { group_by: p.group_by } : {}),
      ...(p.filters ? { filters: p.filters } : {}),
    }).toString();
    return req<QueryResult>(`/query?${qs}`);
  },

  ingest: (body: string, format: string) =>
    fetch(`/api/ingest?format=${format}`, {
      method: "POST",
      headers: { "content-type": "text/plain" },
      body,
    }).then(async (r) => ({ status: r.status, body: (await r.json()) as IngestResult })),

  alerts: () => req<{ alerts: AlertRule[] }>("/alerts").then((r) => r.alerts),
  createAlert: (body: AlertRuleBody) =>
    req<AlertRule>("/alerts", { method: "POST", body: JSON.stringify(body) }),
  updateAlert: (id: string, body: AlertRuleBody) =>
    req<AlertRule>(`/alerts/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteAlert: (id: string) => req<void>(`/alerts/${id}`, { method: "DELETE" }),
  alertHistory: (limit = 30) =>
    req<{ events: AlertEvent[] }>(`/alerts/history?limit=${limit}`).then((r) => r.events),

  startDemo: () => req<unknown>("/demo/start", { method: "POST" }),
  stopDemo: () => req<unknown>("/demo/stop", { method: "POST" }),
  seed: (minutes: number) =>
    req<{ backfilled_steps: number }>("/seed", {
      method: "POST",
      body: JSON.stringify({ minutes, step_seconds: 5 }),
    }),
  reset: () => req<{ ok: boolean }>("/admin/reset", { method: "POST" }),
};
