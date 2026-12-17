"""Per-element internal history (tier 2): what a vendor's element keeps in
memory or on its own storage. A restart or rollback wipes an NF's history."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from netsim.engine import Simulator


@dataclass(frozen=True)
class NfSample:
    t: float
    offered: float
    served: float
    drop_ratio: float
    error_ratio: float
    cpu: float
    inflight: float
    queue: float
    processing_ms: float  # own processing (base + fault/probe latency)
    latency_ms: float  # own latency incl. queueing
    downstream_ms: float
    memory_mb: float
    replicas: int
    version: str
    waits: dict[str, float] = field(default_factory=dict)  # dependency -> response ms
    config: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class LinkSample:
    t: float
    messages: float
    loss: float
    retransmissions: float
    latency_ms: float
    ng_resets_total: int
    route: str


class InternalHistory:
    def __init__(self, retention_s: float, tick_s: float) -> None:
        self.maxlen = max(1, int(retention_s / tick_s))
        self.nf: dict[str, deque[NfSample]] = {}
        self.link: dict[str, deque[LinkSample]] = {}
        self.since: dict[str, float] = {}

    def record(self, sim: Simulator) -> None:
        t = sim.sim_time
        for name, nf in sim.nfs.items():
            buf = self.nf.setdefault(name, deque(maxlen=self.maxlen))
            buf.append(
                NfSample(
                    t=t,
                    offered=nf.offered_rate,
                    served=nf.served_rate,
                    drop_ratio=nf.drop_ratio,
                    error_ratio=nf.error_ratio,
                    cpu=nf.cpu_utilization,
                    inflight=nf.inflight_utilization,
                    queue=nf.backlog,
                    processing_ms=nf.base_latency_ms + nf.extra_latency_ms,
                    latency_ms=nf.latency_ms,
                    downstream_ms=nf.downstream_ms,
                    memory_mb=nf.memory_mb,
                    replicas=nf.replicas,
                    version=nf.version,
                    waits={d: sim.nfs[d].response_ms for d in nf.depends_on},
                    config=dict(nf.config),
                )
            )
            self.since.setdefault(name, t)
        for name, link in sim.links.items():
            lbuf = self.link.setdefault(name, deque(maxlen=self.maxlen))
            lbuf.append(
                LinkSample(
                    t=t,
                    messages=link.messages_rate,
                    loss=link.loss_ratio,
                    retransmissions=link.retransmissions / sim.tick_s,
                    latency_ms=link.latency_ms,
                    ng_resets_total=link.ng_resets_total,
                    route=link.config.get("route", ""),
                )
            )
            self.since.setdefault(name, t)

    def nf_samples(self, element: str, since: float) -> list[NfSample]:
        return [s for s in self.nf.get(element, ()) if s.t >= since]

    def link_samples(self, element: str, since: float) -> list[LinkSample]:
        return [s for s in self.link.get(element, ()) if s.t >= since]

    def wipe(self, element: str, t: float) -> tuple[float, float] | None:
        """Lose the in-memory history of an NF; returns the lost time range."""
        buf = self.nf.get(element)
        self.since[element] = t
        if not buf:
            return None
        window = (buf[0].t, buf[-1].t)
        buf.clear()
        return window
