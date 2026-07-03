"""Alerting rule engine.

A rule is a threshold over an aggregation of a metric across a trailing window,
e.g. *"avg of http.request.latency_ms (service=api) over 5m > 400"* or
*"rate of logs.count (level=error) over 5m > 10"*. A background evaluator runs
every few seconds and drives each rule through a small state machine:

    ok ──breach──> pending ──held for `for_seconds`──> firing
     ^                │                                   │
     └────────────────┴──────────── no longer breaching ──┘

`for_seconds` is the classic "for" clause: the condition must hold continuously
before the alert fires, which suppresses flapping on a single noisy sample.
Every firing and resolution is written to `alert_events` for a history feed,
and each state change notifies the WebSocket hub so the dashboard reacts live.
"""

import json
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from . import db, query

COMPARATORS: Dict[str, Callable[[float, float], bool]] = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
}


def _now() -> float:
    return time.time()


# --------------------------------------------------------------------------- #
# Rule CRUD
# --------------------------------------------------------------------------- #

def _row_to_rule(row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "metric": row["metric"],
        "tag_filters": json.loads(row["tag_filters"]),
        "agg": row["agg"],
        "comparator": row["comparator"],
        "threshold": row["threshold"],
        "window_seconds": row["window_seconds"],
        "for_seconds": row["for_seconds"],
        "enabled": bool(row["enabled"]),
        "created_at": row["created_at"],
    }


def create_rule(data: Dict[str, Any]) -> Dict[str, Any]:
    rid = uuid.uuid4().hex[:12]
    conn = db.get_conn()
    conn.execute(
        """INSERT INTO alert_rules
           (id, name, metric, tag_filters, agg, comparator, threshold,
            window_seconds, for_seconds, enabled, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            rid, data["name"], data["metric"], json.dumps(data.get("tag_filters", {})),
            data.get("agg", "avg"), data.get("comparator", ">"), data["threshold"],
            data.get("window_seconds", 300), data.get("for_seconds", 0),
            int(data.get("enabled", True)), _now(),
        ),
    )
    conn.commit()
    return get_rule(rid)


def get_rule(rid: str) -> Optional[Dict[str, Any]]:
    row = db.get_conn().execute("SELECT * FROM alert_rules WHERE id = ?", (rid,)).fetchone()
    return _row_to_rule(row) if row else None


def list_rules() -> List[Dict[str, Any]]:
    rows = db.get_conn().execute("SELECT * FROM alert_rules ORDER BY created_at").fetchall()
    return [_row_to_rule(r) for r in rows]


def update_rule(rid: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not get_rule(rid):
        return None
    conn = db.get_conn()
    conn.execute(
        """UPDATE alert_rules SET name=?, metric=?, tag_filters=?, agg=?,
               comparator=?, threshold=?, window_seconds=?, for_seconds=?, enabled=?
           WHERE id=?""",
        (
            data["name"], data["metric"], json.dumps(data.get("tag_filters", {})),
            data.get("agg", "avg"), data.get("comparator", ">"), data["threshold"],
            data.get("window_seconds", 300), data.get("for_seconds", 0),
            int(data.get("enabled", True)), rid,
        ),
    )
    conn.commit()
    return get_rule(rid)


def delete_rule(rid: str) -> bool:
    conn = db.get_conn()
    cur = conn.execute("DELETE FROM alert_rules WHERE id = ?", (rid,))
    conn.execute("DELETE FROM alert_events WHERE rule_id = ?", (rid,))
    conn.commit()
    return cur.rowcount > 0


def history(rid: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    conn = db.get_conn()
    if rid:
        rows = conn.execute(
            "SELECT * FROM alert_events WHERE rule_id = ? ORDER BY ts DESC LIMIT ?",
            (rid, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM alert_events ORDER BY ts DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------- #
# Evaluator
# --------------------------------------------------------------------------- #

class Evaluator:
    def __init__(self, interval: float = 3.0) -> None:
        self._interval = interval
        self._stop = threading.Event()
        self._thread = None
        self.on_change: Optional[Callable[[], None]] = None
        # rule_id -> {state, since, value, pending_since}
        self._state: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="alerts", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.evaluate_all()
            except Exception:  # noqa: BLE001
                pass

    def evaluate_all(self) -> None:
        changed = False
        for rule in list_rules():
            if self._evaluate(rule):
                changed = True
        if changed and self.on_change:
            self.on_change()

    def _record_event(self, rule_id: str, state: str, value: Optional[float], message: str) -> None:
        conn = db.get_conn()
        conn.execute(
            "INSERT INTO alert_events (rule_id, state, value, ts, message) VALUES (?, ?, ?, ?, ?)",
            (rule_id, state, value, _now(), message),
        )
        conn.commit()

    def _evaluate(self, rule: Dict[str, Any]) -> bool:
        """Advance one rule's state machine. Returns True if the state changed."""
        rid = rule["id"]
        prev = self._state.get(rid, {"state": "ok", "since": _now(), "value": None, "pending_since": None})

        if not rule["enabled"]:
            if prev["state"] != "disabled":
                with self._lock:
                    self._state[rid] = {"state": "disabled", "since": _now(), "value": None, "pending_since": None}
                return True
            return False

        value = query.scalar(rule["metric"], rule["agg"], rule["window_seconds"], rule["tag_filters"])
        now = _now()
        cmp = COMPARATORS[rule["comparator"]]
        breaching = value is not None and cmp(value, rule["threshold"])

        state = prev["state"]
        pending_since = prev.get("pending_since")
        new_state = state
        changed = False

        if breaching:
            if state in ("ok", "disabled"):
                new_state = "pending" if rule["for_seconds"] > 0 else "firing"
                pending_since = now
                if new_state == "firing":
                    self._record_event(rid, "firing", value, self._msg(rule, value))
                changed = True
            elif state == "pending":
                if now - (pending_since or now) >= rule["for_seconds"]:
                    new_state = "firing"
                    self._record_event(rid, "firing", value, self._msg(rule, value))
                    changed = True
            # firing stays firing
        else:
            if state == "firing":
                new_state = "ok"
                self._record_event(rid, "resolved", value, f"{rule['name']} resolved")
                changed = True
            elif state in ("pending", "disabled"):
                new_state = "ok"
                changed = True

        with self._lock:
            self._state[rid] = {
                "state": new_state,
                "since": now if new_state != state else prev["since"],
                "value": value,
                "pending_since": pending_since if new_state == "pending" else None,
            }
        return changed

    @staticmethod
    def _msg(rule: Dict[str, Any], value: Optional[float]) -> str:
        v = "n/a" if value is None else f"{value:.2f}"
        return (
            f"{rule['name']}: {rule['agg']}({rule['metric']}) = {v} "
            f"{rule['comparator']} {rule['threshold']}"
        )

    def snapshot(self) -> List[Dict[str, Any]]:
        """Current state of every rule, for the dashboard."""
        out = []
        for rule in list_rules():
            st = self._state.get(rule["id"], {"state": "ok", "since": None, "value": None})
            out.append({**rule, "state": st["state"], "current_value": st.get("value"), "since": st.get("since")})
        return out

    def summary(self) -> Dict[str, int]:
        states = [s["state"] for s in self._state.values()]
        return {
            "firing": states.count("firing"),
            "pending": states.count("pending"),
            "ok": states.count("ok"),
            "total": len(list_rules()),
        }
