"""Pydantic request/response schemas."""

from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field


class Event(BaseModel):
    """A single normalised metric sample."""

    name: str = Field(..., description="Metric name, e.g. 'http.request.latency_ms'")
    value: float = 0.0
    tags: Dict[str, str] = Field(default_factory=dict)
    ts: Optional[float] = Field(
        default=None, description="Unix seconds. Defaults to ingest-time if omitted."
    )


class IngestBody(BaseModel):
    """JSON ingestion accepts a single event, a list, or {'events': [...]}."""

    events: Optional[List[Event]] = None


# Accept any of: {event fields}, [event, ...], {"events": [...]}
IngestPayload = Union[Event, List[Event], IngestBody]


class AlertRuleIn(BaseModel):
    name: str = Field(..., min_length=1)
    metric: str = Field(..., min_length=1)
    tag_filters: Dict[str, str] = Field(default_factory=dict)
    agg: str = Field(default="avg")
    comparator: str = Field(default=">", pattern=r"^(>|>=|<|<=)$")
    threshold: float
    window_seconds: int = Field(default=300, ge=5, le=86400)
    for_seconds: int = Field(default=0, ge=0, le=86400)
    enabled: bool = True


class SeedRequest(BaseModel):
    minutes: int = Field(default=30, ge=1, le=1440, description="How far back to backfill")
    step_seconds: float = Field(default=5.0, ge=0.5, le=60)
