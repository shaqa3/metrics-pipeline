"""SQLite storage layer for the time-series pipeline.

Everything lives in one SQLite database, in WAL mode so the query API (readers)
never blocks the ingestion flusher (the writer). A single process-wide
`write_lock` serialises the two things that must be atomic across threads:
creating a new series row, and upserting a rollup bucket.

Layout (see the README for the "why"):

    series   — one row per unique (name, tags) combination. This IS the
               cardinality of the store. A stable `fingerprint` dedupes them.
    points   — raw samples: (series_id, ts, value). The high-resolution truth,
               kept only for a retention window (RAW_RETENTION_SECONDS).
    rollups  — per-minute pre-aggregates (count/sum/min/max) per series. Cheap,
               bounded, and kept far longer than raw — this is what makes long
               time-range queries fast and what survives raw retention.
    alert_rules / alert_events — the alerting engine's config + firing history.
"""

import os
import sqlite3
import threading

DB_PATH = os.environ.get(
    "METRICS_DB",
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "metrics.db"),
)

# Serialises series creation and rollup upserts. All writers live in one
# process, so a plain lock is enough (and simpler than juggling SQLite's own
# locking for the read-modify-write we do on rollups).
write_lock = threading.Lock()

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS series (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    tags        TEXT NOT NULL DEFAULT '{}',
    fingerprint TEXT NOT NULL UNIQUE,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_series_name ON series(name);

CREATE TABLE IF NOT EXISTS points (
    series_id INTEGER NOT NULL,
    ts        REAL NOT NULL,
    value     REAL NOT NULL
);
-- The hot query path: points for a series within a time range.
CREATE INDEX IF NOT EXISTS idx_points_series_ts ON points(series_id, ts);
-- Retention sweeps delete by ts across all series.
CREATE INDEX IF NOT EXISTS idx_points_ts ON points(ts);

CREATE TABLE IF NOT EXISTS rollups (
    series_id INTEGER NOT NULL,
    bucket    INTEGER NOT NULL,   -- unix minute (floor(ts / 60))
    count     INTEGER NOT NULL,
    sum       REAL NOT NULL,
    min       REAL NOT NULL,
    max       REAL NOT NULL,
    PRIMARY KEY (series_id, bucket)
);
CREATE INDEX IF NOT EXISTS idx_rollups_bucket ON rollups(bucket);

CREATE TABLE IF NOT EXISTS alert_rules (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    metric         TEXT NOT NULL,
    tag_filters    TEXT NOT NULL DEFAULT '{}',
    agg            TEXT NOT NULL DEFAULT 'avg',
    comparator     TEXT NOT NULL DEFAULT '>',
    threshold      REAL NOT NULL,
    window_seconds INTEGER NOT NULL DEFAULT 300,
    for_seconds    INTEGER NOT NULL DEFAULT 0,
    enabled        INTEGER NOT NULL DEFAULT 1,
    created_at     REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id  TEXT NOT NULL,
    state    TEXT NOT NULL,       -- 'firing' | 'resolved'
    value    REAL,
    ts       REAL NOT NULL,
    message  TEXT
);
CREATE INDEX IF NOT EXISTS idx_alert_events_rule ON alert_events(rule_id, ts);
"""


def get_conn() -> sqlite3.Connection:
    """Return a thread-local connection (SQLite connections aren't shareable)."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")  # WAL + NORMAL is durable enough here
        _local.conn = conn
    return conn


def init_db() -> None:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_conn()
    conn.executescript(SCHEMA)
    conn.commit()


def reset_db() -> None:
    """Wipe all data — used by tests and the /api/admin/reset endpoint."""
    conn = get_conn()
    for tbl in ("points", "rollups", "series", "alert_rules", "alert_events"):
        conn.execute(f"DELETE FROM {tbl}")
    conn.commit()
