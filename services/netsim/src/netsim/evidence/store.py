"""Evidence obtained by probes and snapshots (copies that survive restarts)."""

from __future__ import annotations

from dataclasses import dataclass, field

from mvrca_common.schemas import EvidenceDestroyed, EvidenceItem


@dataclass
class Snapshot:
    snapshot_id: str
    element: str
    domain: str
    created_at: float
    requested_by: str | None
    evidence_ids: list[str] = field(default_factory=list)


class EvidenceStore:
    def __init__(self) -> None:
        self.items: dict[str, EvidenceItem] = {}
        self.snapshots: dict[str, Snapshot] = {}
        self.destroyed: list[EvidenceDestroyed] = []
        self._seq = 0
        self._snap_seq = 0

    def next_id(self) -> str:
        self._seq += 1
        return f"ev-{self._seq:05d}"

    def next_snapshot_id(self) -> str:
        self._snap_seq += 1
        return f"snap-{self._snap_seq:03d}"

    def add(self, item: EvidenceItem) -> EvidenceItem:
        self.items[item.evidence_id] = item
        return item

    def get(self, evidence_id: str) -> EvidenceItem | None:
        return self.items.get(evidence_id)

    def for_domain(self, domain: str | None = None) -> list[EvidenceItem]:
        return [i for i in self.items.values() if domain is None or i.domain == domain]

    def latest_snapshot(self, element: str, since: float) -> Snapshot | None:
        snaps = [
            s for s in self.snapshots.values() if s.element == element and s.created_at >= since
        ]
        return max(snaps, key=lambda s: s.created_at) if snaps else None
