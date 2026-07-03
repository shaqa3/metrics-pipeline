"""Ingestion pipeline: buffer -> batch flusher, with backpressure.

Producers call `submit()`, which does a *non-blocking* put onto a bounded queue
and returns immediately — the HTTP handler never waits on disk. A single
background flusher thread drains the queue in batches and writes them (points +
rollups) in one transaction, which is what keeps ingestion fast under bursty
load: many small requests amortise into few large writes.

Backpressure is explicit: when the queue is full we *shed* — the event is
dropped and a counter ticks — rather than letting memory grow unbounded or
blocking the caller. `/api/ingest` surfaces the drop count so a client can back
off, and the dashboard shows the shed rate. That's the honest behaviour of a
real ingest tier at its limit.
"""

import queue
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional

from . import series
from .parse import ParsedEvent


class Pipeline:
    def __init__(
        self,
        maxsize: int = 50_000,
        batch_size: int = 1_000,
        flush_interval: float = 0.25,
        tail_size: int = 60,
    ) -> None:
        self._q: "queue.Queue[ParsedEvent]" = queue.Queue(maxsize=maxsize)
        self._batch_size = batch_size
        self._flush_interval = flush_interval
        self._maxsize = maxsize

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.on_flush: Optional[Callable[[], None]] = None  # hub.notify

        # Counters (single writer for the flush ones; submit ones are hot but
        # a lost increment under contention is acceptable for a metric counter).
        self.received = 0
        self.accepted = 0
        self.dropped = 0
        self.flushed_points = 0
        self.flush_batches = 0

        # Rolling per-second accept counts for the live ingest-rate chart.
        self._sec_counts: Dict[int, int] = {}
        # Last-N accepted events for the live tail in the UI.
        self._tail: Deque[Dict[str, Any]] = deque(maxlen=tail_size)
        self._tail_lock = threading.Lock()

    # -- producer side ------------------------------------------------------- #
    def submit(self, events: List[ParsedEvent]) -> Dict[str, int]:
        """Enqueue events without blocking. Returns {accepted, dropped}."""
        accepted = dropped = 0
        for ev in events:
            self.received += 1
            if ev.ts is None:
                ev.ts = time.time()
            try:
                self._q.put_nowait(ev)
                accepted += 1
            except queue.Full:
                dropped += 1
        self.accepted += accepted
        self.dropped += dropped
        if accepted:
            sec = int(time.time())
            self._sec_counts[sec] = self._sec_counts.get(sec, 0) + accepted
            with self._tail_lock:
                for ev in events[-self._tail.maxlen :]:
                    self._tail.append(
                        {"name": ev.name, "value": ev.value, "tags": ev.tags, "ts": ev.ts}
                    )
        return {"accepted": accepted, "dropped": dropped}

    # -- flusher ------------------------------------------------------------- #
    def start(self) -> None:
        series.warm_cache()
        self._thread = threading.Thread(target=self._run, name="flusher", daemon=True)
        self._thread.start()

    def stop(self, drain: bool = True) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        if drain:
            self._flush_once()  # final drain so nothing buffered is lost on shutdown

    def _run(self) -> None:
        while not self._stop.is_set():
            time.sleep(self._flush_interval)
            self._flush_once()

    def _flush_once(self) -> None:
        rows: List[tuple] = []
        drained = 0
        while drained < self._batch_size:
            try:
                ev = self._q.get_nowait()
            except queue.Empty:
                break
            sid = series.get_or_create(ev.name, ev.tags)
            rows.append((sid, ev.ts, float(ev.value)))
            drained += 1
        if not rows:
            return
        series.write_points(rows)
        self.flushed_points += len(rows)
        self.flush_batches += 1
        self._prune_sec_counts()
        if self.on_flush:
            self.on_flush()

    # -- introspection ------------------------------------------------------- #
    def _prune_sec_counts(self) -> None:
        cutoff = int(time.time()) - 120
        for sec in [s for s in self._sec_counts if s < cutoff]:
            del self._sec_counts[sec]

    def ingest_series(self, window: int = 60) -> List[Dict[str, float]]:
        """Per-second accepted counts over the trailing `window` seconds."""
        now = int(time.time())
        return [
            {"t": now - i, "count": self._sec_counts.get(now - i, 0)}
            for i in range(window - 1, -1, -1)
        ]

    def tail(self) -> List[Dict[str, Any]]:
        with self._tail_lock:
            return list(self._tail)[::-1]  # newest first

    def stats(self) -> Dict[str, Any]:
        depth = self._q.qsize()
        return {
            "received": self.received,
            "accepted": self.accepted,
            "dropped": self.dropped,
            "flushed_points": self.flushed_points,
            "flush_batches": self.flush_batches,
            "queue_depth": depth,
            "queue_capacity": self._maxsize,
            "queue_fill_pct": round(100 * depth / self._maxsize, 2) if self._maxsize else 0,
            "ingest_rate_1s": self._sec_counts.get(int(time.time()) - 1, 0),
        }
