"""Query engine: time-range + aggregation over the time series.

Given a metric, a [start, end] window, a `step` (the downsample bucket width),
an aggregation, and an optional `group_by` tag, produce one or more result
series of (t, value) buckets — the shape a chart wants.

Two storage sources, chosen automatically (and reported back as `source`):

  * **raw**    — reads the `points` table. Full resolution; supports every
                 aggregation including percentiles. Used when the window is
                 inside raw retention and the step is fine (< 1 min).
  * **rollup** — reads the per-minute `rollups` table. Bounded and fast for
                 long ranges, and it's what survives raw retention. Supports
                 count/sum/avg/min/max/rate; percentiles are unavailable from
                 pre-aggregates, so they return null with a note.

This mirrors how real TSDBs serve recent-hi-res vs historical-downsampled reads.
"""

import json
import math
import os
import time
from typing import Any, Dict, List, Optional

from . import db

RAW_RETENTION_SECONDS = int(os.environ.get("METRICS_RAW_RETENTION", str(3600)))

AGGS_RAW = ("count", "sum", "avg", "min", "max", "rate", "p50", "p90", "p95", "p99")
AGGS_ROLLUP = ("count", "sum", "avg", "min", "max", "rate")


def _percentile(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (p / 100) * (len(sorted_vals) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return sorted_vals[lo]
    frac = rank - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def _matching_series(metric: str, tag_filters: Dict[str, str]) -> List[Dict[str, Any]]:
    rows = db.get_conn().execute(
        "SELECT id, tags FROM series WHERE name = ?", (metric,)
    ).fetchall()
    out = []
    for r in rows:
        tags = json.loads(r["tags"])
        if all(tags.get(k) == v for k, v in tag_filters.items()):
            out.append({"id": r["id"], "tags": tags})
    return out


def _choose_source(start: float, step: float) -> str:
    raw_horizon = time.time() - RAW_RETENTION_SECONDS
    if start >= raw_horizon and step < 60:
        return "raw"
    return "rollup"


def _aggregate_bucket(agg: str, values: List[float], step: float) -> Optional[float]:
    if not values:
        return None
    if agg == "count":
        return float(len(values))
    if agg == "sum":
        return sum(values)
    if agg == "avg":
        return sum(values) / len(values)
    if agg == "min":
        return min(values)
    if agg == "max":
        return max(values)
    if agg == "rate":
        return len(values) / step
    if agg.startswith("p"):
        return _percentile(sorted(values), float(agg[1:]))
    return None


def query(
    metric: str,
    start: float,
    end: float,
    step: float,
    agg: str = "avg",
    group_by: Optional[str] = None,
    tag_filters: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    tag_filters = tag_filters or {}
    matched = _matching_series(metric, tag_filters)
    source = _choose_source(start, step)

    if source == "rollup":
        step = max(60.0, round(step / 60) * 60)  # rollups are per-minute
        supported = AGGS_ROLLUP
    else:
        supported = AGGS_RAW
    agg_ok = agg in supported
    note = None if agg_ok else f"'{agg}' needs raw data; range fell back to per-minute rollups"

    n_buckets = max(1, int(math.ceil((end - start) / step)))

    # Group series by the group_by tag value (or a single '__all__' group).
    groups: Dict[str, List[int]] = {}
    for s in matched:
        key = s["tags"].get(group_by, "∅") if group_by else "__all__"
        groups.setdefault(key, []).append(s["id"])

    conn = db.get_conn()
    result_series = []
    for gkey, sids in sorted(groups.items()):
        # bucket index -> list of contributing values
        buckets: List[List[float]] = [[] for _ in range(n_buckets)]
        placeholders = ",".join("?" * len(sids))

        if source == "raw":
            rows = conn.execute(
                f"""SELECT ts, value FROM points
                    WHERE series_id IN ({placeholders}) AND ts >= ? AND ts < ?""",
                (*sids, start, end),
            ).fetchall()
            for r in rows:
                idx = int((r["ts"] - start) // step)
                if 0 <= idx < n_buckets:
                    buckets[idx].append(r["value"])
            points = [
                {"t": round(start + i * step, 3), "v": _aggregate_bucket(agg if agg_ok else "avg", buckets[i], step)}
                for i in range(n_buckets)
            ]
        else:
            # Rollup source: fold per-minute pre-aggregates into step buckets.
            rows = conn.execute(
                f"""SELECT bucket, count, sum, min, max FROM rollups
                    WHERE series_id IN ({placeholders}) AND bucket >= ? AND bucket < ?""",
                (*sids, int(start // 60), int(math.ceil(end / 60))),
            ).fetchall()
            acc = [
                {"count": 0, "sum": 0.0, "min": math.inf, "max": -math.inf}
                for _ in range(n_buckets)
            ]
            for r in rows:
                idx = int((r["bucket"] * 60 - start) // step)
                if 0 <= idx < n_buckets:
                    a = acc[idx]
                    a["count"] += r["count"]
                    a["sum"] += r["sum"]
                    a["min"] = min(a["min"], r["min"])
                    a["max"] = max(a["max"], r["max"])
            points = [
                {"t": round(start + i * step, 3), "v": _rollup_value(agg if agg_ok else "avg", acc[i], step)}
                for i in range(n_buckets)
            ]

        result_series.append({"group": gkey, "points": points})

    return {
        "metric": metric,
        "agg": agg,
        "step": step,
        "start": start,
        "end": end,
        "source": source,
        "note": note,
        "series": result_series,
        "series_count": len(matched),
    }


def _rollup_value(agg: str, a: Dict[str, float], step: float) -> Optional[float]:
    if a["count"] == 0:
        return None
    if agg == "count":
        return float(a["count"])
    if agg == "sum":
        return a["sum"]
    if agg == "avg":
        return a["sum"] / a["count"]
    if agg == "min":
        return a["min"]
    if agg == "max":
        return a["max"]
    if agg == "rate":
        return a["count"] / step
    return a["sum"] / a["count"]  # unsupported agg already noted; show avg


# --------------------------------------------------------------------------- #
# A single scalar over a window — used by the alert evaluator.
# --------------------------------------------------------------------------- #

def scalar(metric: str, agg: str, window_seconds: float, tag_filters: Dict[str, str]) -> Optional[float]:
    now = time.time()
    res = query(
        metric=metric,
        start=now - window_seconds,
        end=now,
        step=window_seconds,
        agg=agg,
        tag_filters=tag_filters,
    )
    if not res["series"]:
        return None
    # Combine across groups (there is one bucket) using the same aggregation.
    vals = [p["v"] for s in res["series"] for p in s["points"] if p["v"] is not None]
    if not vals:
        return None
    if agg in ("sum", "count", "rate"):
        return sum(vals)
    if agg == "min":
        return min(vals)
    if agg == "max":
        return max(vals)
    return sum(vals) / len(vals)  # avg / percentiles: mean across groups
