"""State shared by the runtime, the tier-2 service and the action executor
for one simulator instance (rebuilt on reset)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mvrca_common.schemas import EventType, Streams
from netsim.engine import Simulator, TransientEffects
from netsim.evidence.history import InternalHistory
from netsim.evidence.store import EvidenceStore
from netsim.faults import FaultManager
from netsim.variation import Variation


@dataclass
class SimContext:
    sim: Simulator
    faults: FaultManager
    transient: TransientEffects
    history: InternalHistory
    store: EvidenceStore
    variation: Variation | None = None  # scenario mode "variation" (ADR-0012)
    events: list[tuple[EventType, dict[str, Any], Streams]] = field(default_factory=list)

    def emit(
        self, event: EventType, payload: dict[str, Any], stream: Streams = Streams.SIM_EVENTS
    ) -> None:
        self.events.append((event, payload, stream))

    def drain(self) -> list[tuple[EventType, dict[str, Any], Streams]]:
        events, self.events = self.events, []
        return events

    def element_class(self, element: str) -> str:
        if element in self.sim.links:
            return "link"
        if element in self.sim.nfs:
            return "gnb" if self.sim.nfs[element].nf_type == "gNB" else "nf"
        raise KeyError(element)
