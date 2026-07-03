# Metrics Pipeline

[![CI](https://github.com/shaqa3/metrics-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/shaqa3/metrics-pipeline/actions/workflows/ci.yml)
![stack](https://img.shields.io/badge/backend-FastAPI-009688) ![stack](https://img.shields.io/badge/frontend-React%2019-61dafb) ![stack](https://img.shields.io/badge/storage-SQLite%20TSDB-003b57)

A miniature **time-series observability pipeline** — ingest → parse → store →
query → visualize → alert — built with **Python (FastAPI)** and **React (Vite +
TypeScript)**. It's self-contained: storage is a roll-your-own SQLite TSDB with
per-minute rollups and retention, so the whole thing runs with just `python` and
`npm` — no ClickHouse, Timescale, Prometheus, or external broker required.

![Metrics Pipeline dashboard — a p95 latency chart grouped by service, live ingest throughput, alert rules with a firing/resolved history, and a live event tail streaming over a WebSocket](assets/dashboard.png)

## Features

- **Ingestion endpoint** (`POST /api/ingest`) that speaks three wire formats and
  normalises them all into the same structured event:
  - **json** — `{name, value, tags, ts}`, a list, or `{"events": [...]}`
  - **statsd / dogstatsd** — `name:value|type|#k:v` line protocol
  - **logfmt** — `level=error service=api latency_ms=53 msg="…"` structured logs,
    where numeric fields become metrics and everything else becomes tags (the
    "logs → metrics" story in miniature).
- **Roll-your-own time-series storage** — raw samples plus per-minute rollups
  (count/sum/min/max), keyed by *series* (a unique name + tag-set), which is the
  unit of **cardinality**.
- **Query API** (`GET /api/query`) with time-range, downsample **step**,
  aggregations (`avg / sum / count / min / max / rate / p50 / p90 / p95 / p99`),
  tag filters, and **group-by** — returning one chart-ready series per group.
- **Retention & downsampling** — a background sweeper trims raw points after an
  hour and keeps the cheap rollups for a week; queries past raw retention
  automatically **fall back to rollups** instead of losing the series.
- **Alerting rule engine** — thresholds over a windowed aggregation
  (*"error rate > 2/s for 10s"*, *"worker p95 latency > 400ms"*) with a
  `pending → firing → resolved` state machine, a `for` clause to suppress
  flapping, and a persisted firing history.
- **Backpressure, made honest** — ingestion is a bounded in-memory buffer drained
  by a batching flusher. When the buffer fills, it **sheds load** (drops + counts
  them, returns `429`) rather than growing unbounded or blocking the caller.
- **Live dashboard** — a query explorer with a multi-series SVG chart, live
  ingest throughput, alert state, and an event tail — all streaming over a
  **WebSocket** with a REST-polling fallback and auto-reconnect.
- **A synthetic load generator** so the dashboard is never empty: it ingests
  realistic HTTP/CPU/log telemetry (with periodic "incidents" that spike the API
  error rate and trip the alerts) through the *same* ingest path as any client.

## Architecture

```
                         FastAPI process (app/main.py)
  producers            ┌───────────────────────────────────────────────────────┐
  (json / statsd  ──▶  │  POST /api/ingest ─▶ parse.py ─▶ Pipeline (bounded q)  │
   / logfmt)           │                                     │  flusher thread   │
                       │                          batches ──▶ series.py ─┐       │
  React dashboard      │   GET /api/query ─▶ query.py ──────────────┐    ▼       │
  ┌────────────┐  REST │                                            │  SQLite    │
  │ query      │◀──────┤   (raw points OR per-minute rollups)  ◀────┴─ points    │
  │ explorer   │       │                                               rollups   │
  │            │  WS    │  Hub ◀── notify() ◀── flusher / alerts / demo (threads)│
  │ live feed  │◀──────┤   ▲ broadcaster task (debounced snapshots)              │
  └────────────┘       │   │                                                     │
                       │  retention.py (sweep)   alerts.py (evaluate every 3s)   │
                       └───────────────────────────────────────────────────────┘
```

Background threads (flusher, retention sweeper, alert evaluator, demo generator)
live outside the asyncio loop; they call a thread-safe `notify()` that wakes a
single debounced broadcaster task, which pushes a fresh snapshot to every
connected dashboard.

## Storage layout & the "why"

The store is deliberately simple but models the real tradeoffs:

| table | role |
|---|---|
| `series` | one row per unique `(name, tags)` — **this is the cardinality** |
| `points` | raw samples `(series_id, ts, value)` — high-resolution truth |
| `rollups` | per-minute `(count, sum, min, max)` per series — cheap & bounded |

- **Cardinality is the cost that matters.** Every distinct tag combination is a
  new series. `logfmt` parsing deliberately drops the free-text `msg` field —
  keeping it as a tag would explode cardinality, the classic observability
  footgun.
- **Recent hi-res, historical downsampled.** Raw points are expensive (one row
  per sample), so they're kept only for `METRICS_RAW_RETENTION` (default 1h).
  Rollups are one bounded row per series per minute, kept for a week. A query
  picks its source automatically and reports it back as `"source": "raw"` or
  `"rollup"` — you can watch the badge in the UI flip as you widen the range.
- **Percentiles need the raw distribution.** `p95` and friends are computed from
  raw values; they can't be reconstructed from count/sum/min/max, so a query that
  falls back to rollups returns a note saying so rather than lying with a made-up
  number.

## Keeping ingestion fast under bursty load

- **The HTTP handler never touches disk.** `POST /api/ingest` parses, does a
  non-blocking enqueue, and returns. All writing happens on one flusher thread.
- **Amortise writes.** The flusher drains up to `batch_size` events and writes
  them — points *and* rollup upserts — in a single transaction, so a thousand
  tiny requests become a handful of big commits.
- **WAL mode** lets the query API read while the flusher writes.
- **Backpressure over blowup.** The queue is bounded. At the limit the pipeline
  sheds load and increments a `dropped` counter (surfaced as a `429` and on the
  dashboard) — the honest behaviour of a real ingest tier under saturation.

## Running it

### Local (two processes)

```bash
make install     # python venv + npm install
make dev         # backend on :8000, dashboard on :5173
```

Open **http://localhost:5173**. The demo generator starts automatically, so the
dashboard fills with live data immediately. Click **Backfill 1h** to give the
query explorer some history to aggregate over.

Or run them separately:

```bash
make backend     # uvicorn app.main:app --reload --port 8000
make frontend    # vite dev server on :5173 (proxies /api -> :8000)
```

### Docker

```bash
docker compose up --build   # backend on :8000, frontend on :4173
```

## API tour

```bash
# Ingest — json, statsd, and logfmt all land in the same store
curl -X POST localhost:8000/api/ingest \
  -d '{"name":"http.request.latency_ms","value":142,"tags":{"service":"api","status":"200"}}'

curl -X POST 'localhost:8000/api/ingest?format=statsd' \
  --data-binary 'http.request.latency_ms:142|ms|#service:api,status:200'

curl -X POST 'localhost:8000/api/ingest?format=logfmt' \
  --data-binary 'level=error service=api status=500 latency_ms=903 msg="payment failed"'

# Query — p95 latency per service over the last 15 minutes, 10s buckets
curl 'localhost:8000/api/query?metric=http.request.latency_ms&agg=p95&step=10&group_by=service'

# Create an alert rule
curl -X POST localhost:8000/api/alerts -H 'content-type: application/json' -d '{
  "name":"API 5xx rate","metric":"http.request.count","tag_filters":{"service":"api","status":"500"},
  "agg":"rate","comparator":">","threshold":2,"window_seconds":60,"for_seconds":10}'
```

Interactive OpenAPI docs are at **http://localhost:8000/docs**.

### Endpoints

| method | path | purpose |
|---|---|---|
| `POST` | `/api/ingest?format=` | ingest json / statsd / logfmt; returns `accepted` vs shed |
| `GET`  | `/api/query` | `metric, agg, step, from, to, group_by, filters` |
| `GET`  | `/api/metrics` | metric catalog with cardinality + tag keys |
| `GET`  | `/api/series` | list series (the cardinality breakdown) |
| `GET`  | `/api/stats` | the full live snapshot (also pushed over the WS) |
| `GET`/`POST`/`PUT`/`DELETE` | `/api/alerts[/{id}]` | manage alert rules |
| `GET`  | `/api/alerts/history` | firing / resolved event log |
| `POST` | `/api/seed` | backfill synthetic history |
| `POST` | `/api/demo/start`·`stop` | toggle the load generator |
| `WS`   | `/api/ws` | live dashboard snapshots |

## Configuration

| env var | default | meaning |
|---|---|---|
| `METRICS_DEMO` | `1` | run the synthetic load generator on boot |
| `METRICS_RAW_RETENTION` | `3600` | seconds to keep raw points |
| `METRICS_ROLLUP_RETENTION` | `604800` | seconds to keep per-minute rollups |
| `METRICS_QUEUE_SIZE` | `50000` | ingest buffer size before backpressure sheds |
| `METRICS_BATCH_SIZE` | `1000` | max events per flush |
| `METRICS_ALERT_INTERVAL` | `3` | alert evaluation cadence (seconds) |
| `METRICS_DB` | `backend/data/metrics.db` | SQLite path |

## Project layout

```
backend/app/
  main.py        FastAPI app + lifespan wiring (ingest/query/alerts/ws routes)
  parse.py       json / statsd / logfmt -> normalised events
  pipeline.py    bounded ingest buffer + batching flusher + backpressure
  series.py      series registry (cardinality) + point/rollup writes
  query.py       time-range + aggregation engine (raw / rollup source selection)
  retention.py   raw + rollup retention sweeper
  alerts.py      rule CRUD + windowed threshold evaluator (state machine)
  demo.py        synthetic load generator + historical backfill
  hub.py         thread-safe WebSocket broadcast hub
  db.py          SQLite schema + connection management
frontend/src/
  App.tsx                 layout + controls
  useLive.ts              WebSocket snapshot hook (+ polling fallback)
  components/
    QueryExplorer.tsx     metric/agg/range/group-by builder + chart
    LineChart.tsx         multi-series time-series chart (inline SVG, no lib)
    AlertsPanel.tsx       rules, create form, firing history
    IngestPlayground.tsx  post json/statsd/logfmt and see the parse result
    StatCards.tsx · IngestRatePanel.tsx · LiveTail.tsx
```

## Tests / CI

GitHub Actions boots the app with FastAPI's `TestClient` (which runs the real
lifespan — flusher, retention, alert evaluator, broadcaster) and exercises the
full path: ingest in all three formats, reject bad payloads, persist, query with
aggregation on raw data, confirm the **rollup fallback** for a coarse historical
range, create/delete an alert rule, and receive a WebSocket snapshot. The
frontend job type-checks and builds; a third job builds both Docker images.
