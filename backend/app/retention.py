"""Retention / downsampling sweeper.

Raw points are expensive (one row per sample); rollups are cheap (one row per
series per minute). So we keep raw only for a short window and let the rollups
carry the long tail — the classic "high-resolution recent, downsampled history"
tradeoff. A background thread periodically:

  * deletes raw `points` older than RAW_RETENTION_SECONDS, and
  * deletes `rollups` older than ROLLUP_RETENTION_SECONDS.

Queries that reach past raw retention automatically read from rollups instead
(see query._choose_source), so trimming raw data silently degrades resolution
rather than losing the series.
"""

import os
import threading
import time
from typing import Any, Dict

from . import db
from .query import RAW_RETENTION_SECONDS

ROLLUP_RETENTION_SECONDS = int(os.environ.get("METRICS_ROLLUP_RETENTION", str(7 * 86400)))


class Retention:
    def __init__(self, interval: float = 30.0) -> None:
        self._interval = interval
        self._stop = threading.Event()
        self._thread = None
        self.last_run = 0.0
        self.points_deleted = 0
        self.rollups_deleted = 0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="retention", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.sweep()
            except Exception:  # noqa: BLE001 — never let the sweeper die
                pass

    def sweep(self) -> Dict[str, int]:
        now = time.time()
        conn = db.get_conn()
        with db.write_lock:
            p = conn.execute(
                "DELETE FROM points WHERE ts < ?", (now - RAW_RETENTION_SECONDS,)
            )
            r = conn.execute(
                "DELETE FROM rollups WHERE bucket < ?",
                (int((now - ROLLUP_RETENTION_SECONDS) // 60),),
            )
            conn.commit()
        self.points_deleted += p.rowcount
        self.rollups_deleted += r.rowcount
        self.last_run = now
        return {"points_deleted": p.rowcount, "rollups_deleted": r.rowcount}

    def stats(self) -> Dict[str, Any]:
        return {
            "raw_retention_seconds": RAW_RETENTION_SECONDS,
            "rollup_retention_seconds": ROLLUP_RETENTION_SECONDS,
            "last_run": self.last_run,
            "points_deleted_total": self.points_deleted,
            "rollups_deleted_total": self.rollups_deleted,
        }
