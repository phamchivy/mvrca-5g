"""Tier-2 service: probes, snapshots and state destruction, per domain.

A domain can only probe the elements it owns. A probe returns an evidence
item with a content hash and loads the probed element for a while
(``configs/probes``). A snapshot captures every applicable kind at once over
the whole retained history; it survives later restarts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mvrca_common.schemas import (
    EventType,
    EvidenceDestroyed,
    EvidenceItem,
    EvidenceKind,
    EvidenceTier,
    ProbeCost,
    ProbeSpec,
    SnapshotSpec,
)
from netsim.evidence.probes import BUILDERS, ProbeInput
from netsim.evidence.store import Snapshot

if TYPE_CHECKING:
    from netsim.context import SimContext

# kinds whose content lives in process memory / pod storage (lost on restart)
VOLATILE = {
    EvidenceKind.COUNTERS,
    EvidenceKind.MEMORY_STATE,
    EvidenceKind.DEBUG_LOG,
    EvidenceKind.TRACE,
}


class Tier2Error(ValueError):
    pass


class Tier2ForbiddenError(Tier2Error):
    pass


class Tier2Service:
    def __init__(
        self,
        ctx: SimContext,
        probes: dict[EvidenceKind, ProbeSpec],
        snapshot: SnapshotSpec,
        bucket_s: float,
        snapshot_validity_s: float,
    ) -> None:
        self.ctx = ctx
        self.probes = probes
        self.snapshot_spec = snapshot
        self.bucket_s = bucket_s
        self.snapshot_validity_s = snapshot_validity_s

    # ------------------------------------------------------------- checks
    def owner(self, element: str) -> str:
        try:
            return self.ctx.sim.element_domain(element)
        except KeyError as exc:
            raise Tier2Error(f"unknown element {element}") from exc

    def check_owner(self, domain: str, element: str) -> None:
        if self.owner(element) != domain:
            raise Tier2ForbiddenError(f"{element} is not owned by domain {domain}")

    def applicable(self, kind: EvidenceKind, element: str) -> bool:
        spec = self.probes.get(kind)
        cls = self.ctx.element_class(element)
        if spec is None or cls not in spec.applies_to or (kind, cls) not in BUILDERS:
            return False
        if cls == "link" and spec.interfaces:
            return self.ctx.sim.links[element].interface in spec.interfaces
        return True

    def kinds_for(self, element: str) -> list[EvidenceKind]:
        return [k for k in self.probes if self.applicable(k, element)]

    # -------------------------------------------------------------- probes
    def _build(
        self,
        domain: str,
        element: str,
        kind: EvidenceKind,
        window_s: float,
        actor: str | None,
        source: str = "probe",
        snapshot_id: str | None = None,
    ) -> EvidenceItem:
        sim, history = self.ctx.sim, self.ctx.history
        now = sim.sim_time
        spec = self.probes[kind]
        window_s = min(window_s, spec.max_window_s)
        available = history.since.get(element, 0.0)
        since = max(now - window_s, available)
        data = BUILDERS[(kind, self.ctx.element_class(element))](
            ProbeInput(sim, history, element, since, now, self.bucket_s)
        )
        if self.ctx.variation is not None:  # measurement noise, before hashing
            data = self.ctx.variation.noisy(data)
        item = EvidenceItem(
            evidence_id=self.ctx.store.next_id(),
            domain=domain,
            nf=element,
            kind=kind,
            tier=EvidenceTier.TIER2,
            created_at=now,
            window=(since, now),
            source="snapshot" if source == "snapshot" else "probe",
            snapshot_id=snapshot_id,
            requested_by=actor,
            data=data,
        )
        return self.ctx.store.add(item)

    def _apply_cost(self, element: str, cost: ProbeCost, reason: str) -> None:
        self.ctx.transient.add(
            element,
            self.ctx.sim.sim_time,
            cost.duration_s,
            capacity_factor=cost.capacity_factor,
            extra_latency_ms=cost.extra_latency_ms,
            reason=reason,
        )

    def inspect(self, element: str, kind: EvidenceKind, window_s: float = 300.0) -> dict[str, Any]:
        """Evidence content without cost or record (calibration, tests)."""
        sim, history = self.ctx.sim, self.ctx.history
        now = sim.sim_time
        since = max(
            now - min(window_s, self.probes[kind].max_window_s), history.since.get(element, 0.0)
        )
        return BUILDERS[(kind, self.ctx.element_class(element))](
            ProbeInput(sim, history, element, since, now, self.bucket_s)
        )

    def probe(
        self,
        domain: str,
        element: str,
        kind: EvidenceKind,
        window_s: float = 300.0,
        actor: str | None = None,
    ) -> EvidenceItem:
        self.check_owner(domain, element)
        if not self.applicable(kind, element):
            raise Tier2Error(f"probe {kind} does not apply to {element}")
        item = self._build(domain, element, kind, window_s, actor)
        self._apply_cost(element, self.probes[kind].cost, f"probe {kind}")
        self.ctx.emit(
            EventType.PROBE_EXECUTED,
            {
                "evidence_id": item.evidence_id,
                "domain": domain,
                "element": element,
                "kind": kind,
                "hash": item.content_hash(),
                "actor": actor,
            },
        )
        return item

    def snapshot(
        self, domain: str, element: str, actor: str | None = None
    ) -> tuple[Snapshot, list[EvidenceItem]]:
        self.check_owner(domain, element)
        store = self.ctx.store
        snap = Snapshot(
            snapshot_id=store.next_snapshot_id(),
            element=element,
            domain=domain,
            created_at=self.ctx.sim.sim_time,
            requested_by=actor,
        )
        items = [
            self._build(
                domain,
                element,
                kind,
                self.probes[kind].max_window_s,
                actor,
                source="snapshot",
                snapshot_id=snap.snapshot_id,
            )
            for kind in self.kinds_for(element)
        ]
        snap.evidence_ids = [i.evidence_id for i in items]
        store.snapshots[snap.snapshot_id] = snap
        self._apply_cost(element, self.snapshot_spec.cost, "snapshot")
        self.ctx.emit(
            EventType.SNAPSHOT_TAKEN,
            {
                "snapshot_id": snap.snapshot_id,
                "domain": domain,
                "element": element,
                "actor": actor,
                "items": [
                    {"evidence_id": i.evidence_id, "kind": i.kind, "hash": i.content_hash()}
                    for i in items
                ],
            },
        )
        return snap, items

    # --------------------------------------------------------- destruction
    def wipe(self, element: str, by: str) -> EvidenceDestroyed | None:
        """In-memory state of ``element`` is lost (restart, rollback)."""
        now = self.ctx.sim.sim_time
        window = self.ctx.history.wipe(element, now)
        if window is None:
            return None
        kinds = [k for k in self.kinds_for(element) if k in VOLATILE]
        snap = self.ctx.store.latest_snapshot(element, now - self.snapshot_validity_s)
        record = EvidenceDestroyed(
            element=element,
            domain=self.owner(element),
            kinds=kinds,
            window=window,
            destroyed_at=now,
            destroyed_by=by,
            preserved_by=snap.snapshot_id if snap else None,
        )
        self.ctx.store.destroyed.append(record)
        self.ctx.emit(EventType.EVIDENCE_DESTROYED, record.model_dump(mode="json"))
        return record
