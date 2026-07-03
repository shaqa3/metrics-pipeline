"""Series registry + point/rollup writes.

A *series* is a unique (name, tags) pair — the unit of cardinality. Every raw
sample points at a series_id, and every write also folds the sample into that
series' per-minute rollup bucket. Resolving (name, tags) -> id on every point
would be a DB round-trip per sample, so we keep a process-wide fingerprint->id
cache; it's only ever appended to, so reads are lock-free after warm-up.
"""

import json
import threading
from typing import Any, Dict, List, Optional, Tuple

from . import db

# fingerprint -> series_id. Warmed from the DB on startup, appended on new series.
_cache: Dict[str, int] = {}
_cache_lock = threading.Lock()


def fingerprint(name: str, tags: Dict[str, str]) -> str:
    """Stable identity for a series: name + tags sorted by key."""
    items = ",".join(f"{k}={tags[k]}" for k in sorted(tags))
    return f"{name}{{{items}}}"


def warm_cache() -> None:
    _cache.clear()
    for row in db.get_conn().execute("SELECT id, fingerprint FROM series"):
        _cache[row["fingerprint"]] = row["id"]


def get_or_create(name: str, tags: Dict[str, str]) -> int:
    fp = fingerprint(name, tags)
    sid = _cache.get(fp)
    if sid is not None:
        return sid
    with _cache_lock:
        sid = _cache.get(fp)  # re-check under lock
        if sid is not None:
            return sid
        conn = db.get_conn()
        cur = conn.execute(
            "INSERT INTO series (name, tags, fingerprint, created_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(fingerprint) DO NOTHING",
            (name, json.dumps(tags, sort_keys=True), fp, _now()),
        )
        conn.commit()
        if cur.lastrowid and cur.rowcount:
            sid = cur.lastrowid
        else:  # lost a race with another thread/process — read it back
            sid = conn.execute(
                "SELECT id FROM series WHERE fingerprint = ?", (fp,)
            ).fetchone()["id"]
        _cache[fp] = sid
        return sid


def _now() -> float:
    import time

    return time.time()


def write_points(rows: List[Tuple[int, float, float]]) -> None:
    """Bulk-insert raw samples and update their per-minute rollups.

    `rows` is a list of (series_id, ts, value). The rollup upsert is what keeps
    long-range queries cheap: one bounded row per series per minute regardless
    of sample rate.
    """
    if not rows:
        return
    conn = db.get_conn()
    with db.write_lock:
        conn.executemany("INSERT INTO points (series_id, ts, value) VALUES (?, ?, ?)", rows)
        conn.executemany(
            """INSERT INTO rollups (series_id, bucket, count, sum, min, max)
               VALUES (?, ?, 1, ?, ?, ?)
               ON CONFLICT(series_id, bucket) DO UPDATE SET
                   count = count + 1,
                   sum   = sum + excluded.sum,
                   min   = MIN(min, excluded.min),
                   max   = MAX(max, excluded.max)""",
            [(sid, int(ts // 60), val, val, val) for sid, ts, val in rows],
        )
        conn.commit()


# --------------------------------------------------------------------------- #
# Introspection for the UI
# --------------------------------------------------------------------------- #

def list_series(name: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
    conn = db.get_conn()
    if name:
        rows = conn.execute(
            "SELECT * FROM series WHERE name = ? ORDER BY id LIMIT ?", (name, limit)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM series ORDER BY id LIMIT ?", (limit,)).fetchall()
    return [
        {"id": r["id"], "name": r["name"], "tags": json.loads(r["tags"])} for r in rows
    ]


def metrics_catalog() -> List[Dict[str, Any]]:
    """Distinct metric names with their series count (cardinality) and tag keys."""
    conn = db.get_conn()
    rows = conn.execute("SELECT name, tags FROM series").fetchall()
    agg: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        entry = agg.setdefault(r["name"], {"name": r["name"], "cardinality": 0, "tag_keys": set()})
        entry["cardinality"] += 1
        entry["tag_keys"].update(json.loads(r["tags"]).keys())
    out = [
        {"name": e["name"], "cardinality": e["cardinality"], "tag_keys": sorted(e["tag_keys"])}
        for e in agg.values()
    ]
    return sorted(out, key=lambda e: -e["cardinality"])


def total_cardinality() -> int:
    return db.get_conn().execute("SELECT COUNT(*) FROM series").fetchone()[0]
