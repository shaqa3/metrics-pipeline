"""FastAPI application: ingest -> parse -> store -> query -> visualize.

Lifespan starts the whole pipeline: the ingestion flusher, the retention
sweeper, the alert evaluator, the WebSocket broadcaster, and (optionally) the
synthetic demo generator. Everything is torn down cleanly on shutdown.
"""

import asyncio
import os
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from . import alerts, db, demo, query, series
from .hub import Hub
from .models import AlertRuleIn, SeedRequest
from .parse import ParseError, parse
from .pipeline import Pipeline
from .retention import Retention

pipeline = Pipeline(
    maxsize=int(os.environ.get("METRICS_QUEUE_SIZE", "50000")),
    batch_size=int(os.environ.get("METRICS_BATCH_SIZE", "1000")),
)
retention = Retention(interval=float(os.environ.get("METRICS_RETENTION_INTERVAL", "30")))
evaluator = alerts.Evaluator(interval=float(os.environ.get("METRICS_ALERT_INTERVAL", "3")))
generator = demo.DemoGenerator(pipeline)
hub = Hub()


def build_snapshot() -> Dict[str, Any]:
    """The live payload pushed to every dashboard client."""
    return {
        "ingest": pipeline.stats(),
        "ingest_series": pipeline.ingest_series(60),
        "tail": pipeline.tail(),
        "cardinality": series.total_cardinality(),
        "metrics": series.metrics_catalog()[:12],
        "alerts": evaluator.snapshot(),
        "alerts_summary": evaluator.summary(),
        "retention": retention.stats(),
        "demo": generator.status(),
        "now": time.time(),
    }


DEFAULT_RULES = [
    {
        "name": "API error rate high",
        "metric": "http.request.count",
        "tag_filters": {"service": "api", "status": "500"},
        "agg": "rate", "comparator": ">", "threshold": 2.0,
        "window_seconds": 60, "for_seconds": 10,
    },
    {
        "name": "Worker latency p95 high",
        "metric": "http.request.latency_ms",
        "tag_filters": {"service": "worker"},
        "agg": "p95", "comparator": ">", "threshold": 400.0,
        "window_seconds": 120, "for_seconds": 0,
    },
    {
        "name": "CPU saturated",
        "metric": "system.cpu.pct", "tag_filters": {},
        "agg": "avg", "comparator": ">", "threshold": 90.0,
        "window_seconds": 60, "for_seconds": 15,
    },
]


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    if not alerts.list_rules():  # seed example rules on first boot
        for r in DEFAULT_RULES:
            alerts.create_rule(r)

    hub.bind(asyncio.get_running_loop(), build_snapshot)
    pipeline.on_flush = hub.notify
    evaluator.on_change = hub.notify

    pipeline.start()
    retention.start()
    evaluator.start()
    if os.environ.get("METRICS_DEMO", "1") == "1":
        generator.start()
    broadcaster = asyncio.create_task(hub.run())
    try:
        yield
    finally:
        broadcaster.cancel()
        generator.stop()
        evaluator.stop()
        retention.stop()
        pipeline.stop()


app = FastAPI(title="Metrics Pipeline", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


# --------------------------------------------------------------------------- #
# Ingestion
# --------------------------------------------------------------------------- #

@app.post("/api/ingest")
async def ingest(request: Request, format: Optional[str] = None):
    """Ingest metrics in json / statsd / logfmt. Body is parsed, normalised, and
    enqueued (non-blocking). Returns how many were accepted vs shed (backpressure)."""
    raw = (await request.body()).decode("utf-8", errors="replace")
    if not raw.strip():
        raise HTTPException(400, "empty body")
    try:
        events = parse(raw, fmt=format, content_type=request.headers.get("content-type"))
    except ParseError as e:
        raise HTTPException(422, str(e))
    result = pipeline.submit(events)
    status = 202 if result["dropped"] == 0 else 429  # 429 = shed under backpressure
    return _json(status, {"parsed": len(events), **result})


# --------------------------------------------------------------------------- #
# Query
# --------------------------------------------------------------------------- #

@app.get("/api/query")
def run_query(
    metric: str,
    agg: str = "avg",
    step: float = Query(10.0, gt=0),
    from_: float = Query(None, alias="from"),
    to: float = Query(None),
    group_by: Optional[str] = None,
    filters: Optional[str] = Query(None, description="tag filters as k:v,k2:v2"),
):
    now = time.time()
    start = from_ if from_ is not None else now - 900
    end = to if to is not None else now
    if end <= start:
        raise HTTPException(400, "'to' must be after 'from'")
    return query.query(
        metric=metric, start=start, end=end, step=step, agg=agg,
        group_by=group_by, tag_filters=_parse_filters(filters),
    )


# --------------------------------------------------------------------------- #
# Catalog / introspection
# --------------------------------------------------------------------------- #

@app.get("/api/metrics")
def get_metrics():
    return {"metrics": series.metrics_catalog()}


@app.get("/api/series")
def get_series(name: Optional[str] = None, limit: int = Query(500, le=2000)):
    return {"series": series.list_series(name, limit), "cardinality": series.total_cardinality()}


@app.get("/api/stats")
def get_stats():
    return build_snapshot()


# --------------------------------------------------------------------------- #
# Alerts
# --------------------------------------------------------------------------- #

@app.get("/api/alerts")
def get_alerts():
    return {"alerts": evaluator.snapshot(), "summary": evaluator.summary()}


@app.post("/api/alerts", status_code=201)
def create_alert(rule: AlertRuleIn):
    created = alerts.create_rule(rule.model_dump())
    evaluator.evaluate_all()
    hub.notify()
    return created


@app.put("/api/alerts/{rule_id}")
def update_alert(rule_id: str, rule: AlertRuleIn):
    updated = alerts.update_rule(rule_id, rule.model_dump())
    if not updated:
        raise HTTPException(404, "rule not found")
    hub.notify()
    return updated


@app.delete("/api/alerts/{rule_id}", status_code=204)
def delete_alert(rule_id: str):
    if not alerts.delete_rule(rule_id):
        raise HTTPException(404, "rule not found")
    hub.notify()


@app.get("/api/alerts/history")
def alerts_history(rule_id: Optional[str] = None, limit: int = Query(50, le=500)):
    return {"events": alerts.history(rule_id, limit)}


# --------------------------------------------------------------------------- #
# Demo / admin
# --------------------------------------------------------------------------- #

@app.post("/api/demo/start")
def demo_start():
    generator.start()
    hub.notify()
    return generator.status()


@app.post("/api/demo/stop")
def demo_stop():
    generator.stop()
    hub.notify()
    return generator.status()


@app.post("/api/seed")
def seed(req: SeedRequest):
    written = demo.backfill(req.minutes, req.step_seconds)
    hub.notify()
    return {"backfilled_steps": written, "minutes": req.minutes}


@app.post("/api/admin/reset")
def reset():
    db.reset_db()
    series.warm_cache()
    for r in DEFAULT_RULES:
        alerts.create_rule(r)
    hub.notify()
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"status": "ok", "ingest": pipeline.stats(), "clients": hub.client_count}


# --------------------------------------------------------------------------- #
# Live feed
# --------------------------------------------------------------------------- #

@app.websocket("/api/ws")
async def ws_feed(websocket: WebSocket):
    await hub.connect(websocket)
    try:
        await hub.send_snapshot(websocket)
        while True:
            await websocket.receive_text()  # client sends nothing; keeps the socket open
    except WebSocketDisconnect:
        hub.disconnect(websocket)
    except Exception:  # noqa: BLE001
        hub.disconnect(websocket)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _parse_filters(raw: Optional[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not raw:
        return out
    for pair in raw.split(","):
        if ":" in pair:
            k, _, v = pair.partition(":")
            out[k.strip()] = v.strip()
    return out


def _json(status: int, body: Dict[str, Any]):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=status, content=body)
