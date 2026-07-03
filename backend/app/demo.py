"""Synthetic load generator + historical backfill.

So the dashboard is never empty, a background generator continuously ingests a
realistic mix of telemetry: HTTP request latencies (tagged by service + status,
with occasional error bursts), a CPU gauge that drifts, and structured log lines
fed through the real logfmt parser. It goes through the *same* `pipeline.submit`
path as any external producer — no back doors — so backpressure, rollups, and
alerts all exercise for real.

`backfill()` writes straight to storage across past timestamps to give queries
some history to aggregate on a fresh boot.
"""

import math
import random
import threading
import time
from typing import List

from . import series
from .parse import ParsedEvent, parse_logfmt
from .pipeline import Pipeline

SERVICES = ["api", "web", "worker", "auth"]


class DemoGenerator:
    def __init__(self, pipeline: Pipeline, interval: float = 0.2) -> None:
        self._pipeline = pipeline
        self._interval = interval
        self._stop = threading.Event()
        self._thread = None
        self.enabled = False
        # A slow-moving "incident" that periodically spikes the api error rate.
        self._incident_until = 0.0

    def start(self) -> None:
        self.enabled = True
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="demo", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.enabled = False
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            if self.enabled:
                self._pipeline.submit(self._batch(time.time()))

    def _batch(self, now: float) -> List[ParsedEvent]:
        events: List[ParsedEvent] = []
        incident = now < self._incident_until
        if random.random() < 0.002:  # ~once every few minutes, start an incident
            self._incident_until = now + random.uniform(20, 45)

        for svc in SERVICES:
            base = {"api": 60, "web": 40, "worker": 120, "auth": 30}[svc]
            for _ in range(random.randint(2, 6)):
                err_p = 0.35 if (incident and svc == "api") else 0.03
                status = "500" if random.random() < err_p else random.choice(["200", "200", "204"])
                latency = max(1.0, random.gauss(base, base * 0.4)) * (2.5 if status == "500" else 1.0)
                events.append(
                    ParsedEvent("http.request.latency_ms", round(latency, 1),
                                {"service": svc, "status": status}, now)
                )
                events.append(
                    ParsedEvent("http.request.count", 1.0, {"service": svc, "status": status}, now)
                )
                if status == "500":
                    line = f'level=error service={svc} status=500 latency_ms={latency:.0f} msg="request failed"'
                    for ev in parse_logfmt(line):
                        ev.ts = now
                        events.append(ev)

        cpu = 45 + 25 * math.sin(now / 30) + random.uniform(-5, 5) + (25 if incident else 0)
        events.append(ParsedEvent("system.cpu.pct", round(min(100, max(0, cpu)), 1), {"host": "node-1"}, now))
        return events

    def status(self) -> dict:
        return {"enabled": self.enabled, "incident_active": time.time() < self._incident_until}


def backfill(minutes: int = 30, step_seconds: float = 5.0) -> int:
    """Write synthetic history directly to storage (fast path, no queue)."""
    now = time.time()
    start = now - minutes * 60
    rows: List[tuple] = []
    t = start
    while t < now:
        incident = math.sin(t / 400) > 0.8  # periodic historical incidents
        for svc in SERVICES:
            base = {"api": 60, "web": 40, "worker": 120, "auth": 30}[svc]
            err_p = 0.3 if (incident and svc == "api") else 0.03
            for _ in range(random.randint(1, 4)):
                status = "500" if random.random() < err_p else "200"
                latency = max(1.0, random.gauss(base, base * 0.4)) * (2.5 if status == "500" else 1.0)
                sid = series.get_or_create("http.request.latency_ms", {"service": svc, "status": status})
                rows.append((sid, t, round(latency, 1)))
                sid_c = series.get_or_create("http.request.count", {"service": svc, "status": status})
                rows.append((sid_c, t, 1.0))
        cpu = 45 + 25 * math.sin(t / 30) + random.uniform(-5, 5) + (25 if incident else 0)
        sid_cpu = series.get_or_create("system.cpu.pct", {"host": "node-1"})
        rows.append((sid_cpu, t, round(min(100, max(0, cpu)), 1)))
        if len(rows) >= 2000:
            series.write_points(rows)
            rows = []
        t += step_seconds
    series.write_points(rows)
    return int((now - start) / step_seconds)
