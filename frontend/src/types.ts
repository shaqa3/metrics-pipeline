export interface IngestStats {
  received: number;
  accepted: number;
  dropped: number;
  flushed_points: number;
  flush_batches: number;
  queue_depth: number;
  queue_capacity: number;
  queue_fill_pct: number;
  ingest_rate_1s: number;
}

export interface RatePoint {
  t: number;
  count: number;
}

export interface TailEvent {
  name: string;
  value: number;
  tags: Record<string, string>;
  ts: number;
}

export interface MetricInfo {
  name: string;
  cardinality: number;
  tag_keys: string[];
}

export type AlertState = "ok" | "pending" | "firing" | "disabled";

export interface AlertRule {
  id: string;
  name: string;
  metric: string;
  tag_filters: Record<string, string>;
  agg: string;
  comparator: string;
  threshold: number;
  window_seconds: number;
  for_seconds: number;
  enabled: boolean;
  created_at: number;
  state: AlertState;
  current_value: number | null;
  since: number | null;
}

export interface AlertEvent {
  id: number;
  rule_id: string;
  state: string;
  value: number | null;
  ts: number;
  message: string;
}

export interface RetentionStats {
  raw_retention_seconds: number;
  rollup_retention_seconds: number;
  last_run: number;
  points_deleted_total: number;
  rollups_deleted_total: number;
}

export interface Snapshot {
  type: "snapshot";
  ingest: IngestStats;
  ingest_series: RatePoint[];
  tail: TailEvent[];
  cardinality: number;
  metrics: MetricInfo[];
  alerts: AlertRule[];
  alerts_summary: { firing: number; pending: number; ok: number; total: number };
  retention: RetentionStats;
  demo: { enabled: boolean; incident_active: boolean };
  now: number;
}

export interface QueryPoint {
  t: number;
  v: number | null;
}

export interface QuerySeries {
  group: string;
  points: QueryPoint[];
}

export interface QueryResult {
  metric: string;
  agg: string;
  step: number;
  start: number;
  end: number;
  source: "raw" | "rollup";
  note: string | null;
  series: QuerySeries[];
  series_count: number;
}
