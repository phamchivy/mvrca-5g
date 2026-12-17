"""Evidence items. Tier 1 is always collected; tier 2 exists only on demand,
held by the owning domain, and in-memory tier-2 state is destroyed by
restarts and rollbacks (ADR-0005, ADR-0006)."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class EvidenceTier(StrEnum):
    TIER1 = "tier1"
    TIER2 = "tier2"


class EvidenceKind(StrEnum):
    COUNTERS = "counters"
    ALARM = "alarm"
    LOG = "log"
    DEBUG_LOG = "debug-log"
    TRACE = "trace"
    PCAP = "pcap"
    CORE_DUMP = "core-dump"
    MEMORY_STATE = "memory-state"
    SOFTWARE_VERSION = "software-version"
    CONFIG_HISTORY = "config-history"


class EvidenceItem(BaseModel):
    evidence_id: str
    domain: str
    nf: str | None = Field(default=None, description="Element: NF, gNB or link name")
    kind: EvidenceKind
    tier: EvidenceTier
    created_at: float
    window: tuple[float, float] | None = Field(
        default=None, description="Simulated time range covered by the data"
    )
    source: Literal["probe", "snapshot"] = "probe"
    snapshot_id: str | None = None
    requested_by: str | None = None
    destroyed_at: float | None = None
    destroyed_by: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)

    @property
    def available(self) -> bool:
        return self.destroyed_at is None

    def content_hash(self) -> str:
        """SHA-256 over the canonical JSON of the evidence content."""
        payload = json.dumps(
            {"id": self.evidence_id, "kind": self.kind, "data": self.data},
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode()).hexdigest()


class EvidenceDestroyed(BaseModel):
    """In-memory tier-2 state of an element lost by an action (restart,
    rollback). Copies obtained earlier (probes, snapshots) are not affected."""

    element: str
    domain: str
    kinds: list[EvidenceKind]
    window: tuple[float, float] = Field(description="Time range of the lost state")
    destroyed_at: float
    destroyed_by: str = Field(description="Action id")
    preserved_by: str | None = Field(
        default=None, description="Snapshot of the element taken shortly before, if any"
    )
