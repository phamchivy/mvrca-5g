"""Fault manager: injects catalogue faults, applies them every tick (effect
provider of the simulator) and clears them when their cause is gone."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mvrca_common.schemas import EventType, FaultInstance, FaultSpec
from netsim.faults.injectors import INJECTORS, Injector

if TYPE_CHECKING:
    from netsim.engine import Simulator
    from netsim.variation import Variation


class FaultError(ValueError):
    pass


class FaultManager:
    def __init__(self, catalog: dict[str, FaultSpec]) -> None:
        self.catalog = catalog
        self.instances: list[FaultInstance] = []
        self._injectors: dict[str, Injector] = {}
        self._events: list[tuple[EventType, FaultInstance]] = []
        self._seq = 0
        self.variation: Variation | None = None  # set by the runtime per scenario

    # ---------------------------------------------------------------- queries
    def active(self) -> list[FaultInstance]:
        return [i for i in self.instances if i.active]

    def get(self, instance_id: str) -> FaultInstance:
        for i in self.instances:
            if i.instance_id == instance_id:
                return i
        raise FaultError(f"unknown fault instance {instance_id}")

    def drain_events(self) -> list[tuple[EventType, FaultInstance]]:
        events, self._events = self._events, []
        return events

    # -------------------------------------------------------------- lifecycle
    def inject(
        self,
        sim: Simulator,
        fault_id: str,
        targets: list[str] | None = None,
        params: dict[str, Any] | None = None,
        caused_by: str | None = None,
    ) -> FaultInstance:
        spec = self.catalog.get(fault_id)
        if spec is None:
            raise FaultError(f"unknown fault {fault_id}")
        cls = INJECTORS.get(spec.kind)
        if cls is None:
            raise FaultError(f"{fault_id}: no injector registered for kind {spec.kind}")
        self._seq += 1
        merged = {**spec.params, **(params or {})}
        if self.variation is not None and spec.vary:
            merged = self.variation.params(merged, spec.vary, keep=set(params or {}))
        instance = FaultInstance(
            instance_id=f"{fault_id}-{self._seq:03d}",
            fault_id=fault_id,
            category=spec.category,
            owner_domain=spec.owner_domain,
            targets=list(targets or spec.targets),
            params=merged,
            started_at=sim.sim_time,
            caused_by=caused_by,
        )
        injector = cls(spec, instance)
        try:
            injector.validate(sim)
        except ValueError as exc:
            raise FaultError(str(exc)) from exc
        injector.on_inject(sim)
        self.instances.append(instance)
        self._injectors[instance.instance_id] = injector
        self._events.append((EventType.FAULT_INJECTED, instance))
        return instance

    def clear(self, sim: Simulator, instance_id: str, by: str = "admin") -> FaultInstance:
        instance = self.get(instance_id)
        if instance.active:
            self._close(instance, sim.sim_time, by)
        return instance

    def _close(self, instance: FaultInstance, t: float, by: str | None) -> None:
        instance.cleared_at = t
        instance.cleared_by = by
        self._injectors.pop(instance.instance_id, None)
        self._events.append((EventType.FAULT_CLEARED, instance))

    # ---------------------------------------------------------- effect hook
    def apply(self, sim: Simulator) -> None:
        for instance in self.active():
            injector = self._injectors[instance.instance_id]
            if not injector.active(sim):
                self._close(instance, sim.sim_time, injector.cleared_by(sim))
                continue
            injector.apply(sim)
