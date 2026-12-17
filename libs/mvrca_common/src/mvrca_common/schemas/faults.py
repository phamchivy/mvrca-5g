"""Fault catalogue entries and injected fault instances (ground truth).

The catalogue (``configs/faults/*.yaml``) is shared: agents use it as their
hypothesis space. Fault *instances* are ground truth and travel only on the
``sim.truth`` stream.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class FaultCategory(StrEnum):
    FAULT = "fault"  # a defect that degrades the network
    CHANGE = "change"  # a benign change (maintenance) that may look suspicious
    INDUCED = "induced"  # caused by a remediation action (e.g. F6)


class FaultSpec(BaseModel):
    id: str = Field(description="Catalogue id, e.g. F1")
    name: str
    title: str
    category: FaultCategory = FaultCategory.FAULT
    owner_domain: str
    kind: str = Field(description="Injector registered in netsim, e.g. nf_degradation")
    targets: list[str] = Field(description="Element names (NF, gNB or link)")
    params: dict[str, Any] = Field(default_factory=dict)
    vary: dict[str, Any] = Field(
        default_factory=dict,
        description="Parameters sampled per run under the variation mode: [low, high]",
    )
    description: str = ""
    symptoms_tier1: list[str] = Field(default_factory=list)
    evidence_tier2: list[str] = Field(default_factory=list)
    confused_with: list[str] = Field(default_factory=list)
    fixes: list[str] = Field(default_factory=list)
    references: list[str] = Field(default_factory=list)


class FaultInstance(BaseModel):
    instance_id: str
    fault_id: str
    category: FaultCategory
    owner_domain: str
    targets: list[str]
    params: dict[str, Any] = Field(default_factory=dict)
    started_at: float
    cleared_at: float | None = None
    cleared_by: str | None = Field(default=None, description="Action id or 'admin'")
    caused_by: str | None = Field(default=None, description="Action id for induced faults")

    @property
    def active(self) -> bool:
        return self.cleared_at is None
