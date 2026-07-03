"""Parsing / normalisation: raw input -> structured events.

An ingestion pipeline's value is meeting producers where they are. We accept
three wire formats and normalise all of them into the same `Event` shape
(name, value, tags, ts):

  * **json**   — one event, a list, or {"events": [...]}. The canonical format.
  * **statsd** — dogstatsd line protocol: `name:value|type|#k:v,k2:v2`
                 (one per line). Counters/gauges/timers all collapse to a value.
  * **logfmt** — structured log lines: `level=error service=api latency_ms=53 msg="…"`.
                 Numeric fields become metrics named by their key; non-numeric
                 fields become tags; every line also emits a `logs.count` with a
                 `level` tag. This is the "logs → metrics" story in miniature.

`parse()` picks a parser from an explicit format override or the request's
content-type, defaulting to a sniff of the body's first non-space character.
"""

import json
import re
import shlex
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class ParsedEvent:
    name: str
    value: float = 0.0
    tags: Dict[str, str] = field(default_factory=dict)
    ts: Optional[float] = None


class ParseError(ValueError):
    """Raised when a body can't be parsed in the requested format."""


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #

def parse_json(text: str) -> List[ParsedEvent]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ParseError(f"invalid JSON: {e}") from e

    if isinstance(data, dict) and "events" in data:
        data = data["events"]
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise ParseError("JSON must be an event object, a list, or {'events': [...]}")

    out: List[ParsedEvent] = []
    for i, item in enumerate(data):
        if not isinstance(item, dict) or "name" not in item:
            raise ParseError(f"event #{i} is missing a 'name'")
        tags = {str(k): str(v) for k, v in (item.get("tags") or {}).items()}
        out.append(
            ParsedEvent(
                name=str(item["name"]),
                value=float(item.get("value", 0) or 0),
                tags=tags,
                ts=float(item["ts"]) if item.get("ts") is not None else None,
            )
        )
    return out


# --------------------------------------------------------------------------- #
# statsd / dogstatsd line protocol
# --------------------------------------------------------------------------- #

_STATSD_RE = re.compile(
    r"^(?P<name>[^:]+):(?P<value>-?[0-9.]+)\|(?P<type>[a-zA-Z]+)"
    r"(?:\|@(?P<rate>[0-9.]+))?"
    r"(?:\|#(?P<tags>[^|]+))?\s*$"
)


def _parse_tags_csv(raw: Optional[str]) -> Dict[str, str]:
    tags: Dict[str, str] = {}
    if not raw:
        return tags
    for pair in raw.split(","):
        if not pair:
            continue
        k, _, v = pair.partition(":")
        tags[k.strip()] = v.strip()
    return tags


def parse_statsd(text: str) -> List[ParsedEvent]:
    out: List[ParsedEvent] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        m = _STATSD_RE.match(line)
        if not m:
            raise ParseError(f"line {lineno}: not valid statsd: {line!r}")
        tags = _parse_tags_csv(m.group("tags"))
        tags["_type"] = m.group("type")  # c=counter, g=gauge, ms=timer, h=histogram
        out.append(
            ParsedEvent(name=m.group("name"), value=float(m.group("value")), tags=tags)
        )
    return out


# --------------------------------------------------------------------------- #
# logfmt (structured logs -> metrics)
# --------------------------------------------------------------------------- #

_NUMERIC_RE = re.compile(r"^-?\d+(\.\d+)?$")


def _split_logfmt(line: str) -> List[Tuple[str, str]]:
    # shlex handles quoted values (msg="a b c"); we only care about k=v tokens.
    pairs: List[Tuple[str, str]] = []
    try:
        tokens = shlex.split(line)
    except ValueError:
        tokens = line.split()
    for tok in tokens:
        if "=" in tok:
            k, _, v = tok.partition("=")
            pairs.append((k, v))
    return pairs


def parse_logfmt(text: str) -> List[ParsedEvent]:
    out: List[ParsedEvent] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        pairs = _split_logfmt(line)
        if not pairs:
            continue
        tags = {k: v for k, v in pairs if not _NUMERIC_RE.match(v)}
        # msg is free text, not a useful tag dimension (kills cardinality).
        tags.pop("msg", None)
        # Every log line is one event on logs.count, dimensioned by level.
        out.append(ParsedEvent(name="logs.count", value=1.0, tags=dict(tags)))
        # Each numeric field becomes its own gauge metric.
        for k, v in pairs:
            if _NUMERIC_RE.match(v):
                out.append(ParsedEvent(name=f"log.{k}", value=float(v), tags=dict(tags)))
    return out


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #

PARSERS = {"json": parse_json, "statsd": parse_statsd, "logfmt": parse_logfmt}


def sniff_format(content_type: Optional[str], text: str) -> str:
    if content_type:
        ct = content_type.lower()
        if "json" in ct:
            return "json"
        if "statsd" in ct:
            return "statsd"
        if "logfmt" in ct:
            return "logfmt"
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return "json"
    if "|" in stripped.splitlines()[0] if stripped else False:
        return "statsd"
    return "logfmt"


def parse(text: str, fmt: Optional[str] = None, content_type: Optional[str] = None) -> List[ParsedEvent]:
    chosen = fmt or sniff_format(content_type, text)
    if chosen not in PARSERS:
        raise ParseError(f"unknown format '{chosen}' (want one of {list(PARSERS)})")
    return PARSERS[chosen](text)
