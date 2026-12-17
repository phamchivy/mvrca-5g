"""Effect providers that are not faults.

- ``StaticEffects``: fixed hook values on named elements (tests, experiments).
- ``TransientEffects``: time-limited impairments caused by probes and
  actions (debug logging load, rolling restart, cache warm-up, a route
  switch interruption).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from netsim.engine.simulator import Simulator


class StaticEffects:
    def __init__(self, **hooks: dict[str, float]) -> None:
        self.hooks = hooks  # element -> {hook attribute: value}

    def apply(self, sim: Simulator) -> None:
        for element, attrs in self.hooks.items():
            target: object = sim.nfs[element] if element in sim.nfs else sim.links[element]
            for attr, value in attrs.items():
                setattr(target, attr, value)


@dataclass
class Impairment:
    element: str
    until: float
    capacity_factor: float = 1.0
    extra_latency_ms: float = 0.0
    loss_ratio: float = 0.0
    reason: str = ""


class TransientEffects:
    def __init__(self) -> None:
        self.items: list[Impairment] = []

    def add(
        self,
        element: str,
        now: float,
        duration_s: float,
        *,
        capacity_factor: float = 1.0,
        extra_latency_ms: float = 0.0,
        loss_ratio: float = 0.0,
        reason: str = "",
    ) -> None:
        if duration_s <= 0:
            return
        self.items.append(
            Impairment(
                element, now + duration_s, capacity_factor, extra_latency_ms, loss_ratio, reason
            )
        )

    def active(self, element: str | None = None) -> list[Impairment]:
        return [i for i in self.items if element is None or i.element == element]

    def apply(self, sim: Simulator) -> None:
        now = sim.sim_time
        self.items = [i for i in self.items if i.until > now]
        for i in self.items:
            if i.element in sim.nfs:
                nf = sim.nfs[i.element]
                nf.capacity_factor *= i.capacity_factor
                nf.extra_latency_ms += i.extra_latency_ms
            elif i.element in sim.links:
                link = sim.links[i.element]
                link.extra_latency_ms += i.extra_latency_ms
                link.loss_ratio = 1.0 - (1.0 - link.loss_ratio) * (1.0 - i.loss_ratio)
