"""Events of the norm monitor (``norm.events`` stream)."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

NormEventType = Literal[
    "commitment",  # P3: an agent declared preserved evidence
    "compliance",  # a destructive action was preceded by a snapshot (N1)
    "verified",  # an answer matches its evidence (N2)
    "violation",
    "sanction",
    "adverse-inference",  # N3: destroyed evidence counts against its owner
]


class NormEvent(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    type: NormEventType
    norm: str | None = None
    agent: str | None = None
    domain: str | None = None
    sim_time: float = 0.0
    detail: dict[str, Any] = Field(default_factory=dict)
