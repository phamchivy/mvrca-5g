"""Tier-2 probe and remediation action catalogues (``configs/probes``,
``configs/actions``) and the record of an executed action."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from mvrca_common.schemas.evidence import EvidenceDestroyed, EvidenceKind

ElementClass = Literal["nf", "gnb", "link"]


class ProbeCost(BaseModel):
    """Load caused on the probed element while the probe runs."""

    capacity_factor: float = Field(default=1.0, gt=0, le=1)
    extra_latency_ms: float = Field(default=0.0, ge=0)
    duration_s: float = Field(default=0.0, ge=0)


class ProbeSpec(BaseModel):
    kind: EvidenceKind
    title: str
    applies_to: list[ElementClass]
    interfaces: list[str] = Field(default_factory=list, description="Links only, e.g. [N2]")
    max_window_s: float = 1800
    cost: ProbeCost = ProbeCost()
    description: str = ""


class SnapshotSpec(BaseModel):
    cost: ProbeCost = ProbeCost()
    description: str = ""


class ActionSpec(BaseModel):
    id: str
    title: str
    handler: str | None = Field(default=None, description="Registered handler (default: id)")
    applies_to: ElementClass
    nf_types: list[str] = Field(default_factory=list, description="Allowed NF types (NF only)")
    interfaces: list[str] = Field(default_factory=list, description="Allowed interfaces (links)")
    params: dict[str, Any] = Field(default_factory=dict, description="Defaults, can be overridden")
    config: dict[str, Any] = Field(default_factory=dict, description="Handler configuration")
    vary: dict[str, Any] = Field(
        default_factory=dict,
        description="Under the variation mode: dotted config path -> [low, high] or value",
    )
    wipes_state: bool = False
    side_effects: list[str] = Field(default_factory=list)
    description: str = ""


class ActionRecord(BaseModel):
    action_id: str
    action: str
    domain: str
    targets: list[str]
    params: dict[str, Any] = Field(default_factory=dict)
    actor: str | None = None
    sim_time: float
    effects: list[str] = Field(default_factory=list, description="What the action did")
    evidence_destroyed: list[EvidenceDestroyed] = Field(default_factory=list)
    induced_faults: list[str] = Field(default_factory=list, description="Fault instance ids")
