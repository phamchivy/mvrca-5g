"""Fault injectors, registered by ``kind`` (plugin registry).

An injector sets effect hooks on its target elements every tick while the
fault is active. A fault is tied to the condition that causes it (a software
version, a route revision, a database node): when an action changes that
condition (rollback, route revert, failover) the fault clears by itself and
the action is recorded as the one that cleared it.

To add a fault kind: subclass ``Injector``, decorate it with
``@register("my_kind")`` and reference the kind from a YAML file in
``configs/faults/``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from mvrca_common.schemas import FaultInstance, FaultSpec

if TYPE_CHECKING:
    from netsim.engine import Simulator

INJECTORS: dict[str, type[Injector]] = {}


def register(kind: str) -> Any:
    def wrap(cls: type[Injector]) -> type[Injector]:
        cls.kind = kind
        INJECTORS[kind] = cls
        return cls

    return wrap


class Injector:
    kind: ClassVar[str] = ""
    target_type: ClassVar[str] = "nf"  # nf | link | any

    def __init__(self, spec: FaultSpec, instance: FaultInstance) -> None:
        self.spec = spec
        self.instance = instance

    @property
    def params(self) -> dict[str, Any]:
        return self.instance.params

    @property
    def targets(self) -> list[str]:
        return self.instance.targets

    def ref(self) -> str:
        return str(self.params.get("change_ref", f"change-{self.instance.instance_id}"))

    def validate(self, sim: Simulator) -> None:
        for t in self.targets:
            if self.target_type == "nf" and t not in sim.nfs:
                raise ValueError(f"{self.spec.id}: {t} is not a network function")
            if self.target_type == "link" and t not in sim.links:
                raise ValueError(f"{self.spec.id}: {t} is not a link")
            if t not in sim.nfs and t not in sim.links:
                raise ValueError(f"{self.spec.id}: unknown element {t}")

    def on_inject(self, sim: Simulator) -> None:
        """One-off changes when the fault starts (e.g. deploy a version)."""

    def active(self, sim: Simulator) -> bool:
        """False once the causing condition is gone."""
        return True

    def cleared_by(self, sim: Simulator) -> str | None:
        for t in self.targets:
            el = sim.nfs.get(t) or sim.links.get(t)
            by = getattr(el, "last_change_by", None)
            if by:
                return str(by)
        return None

    def apply(self, sim: Simulator) -> None:
        """Set effect hooks for this tick."""

    def age(self, sim: Simulator) -> float:
        return sim.sim_time - self.instance.started_at

    def ramp(self, age: float) -> float:
        ramp_s = float(self.params.get("ramp_s", 0.0))
        if ramp_s <= 0:
            return 1.0
        return min(max(age / ramp_s, 0.0), 1.0)


@register("nf_degradation")
class NfDegradation(Injector):
    """Degraded NF: capacity, latency, errors, memory leak.

    params: set_version, set_config {key: value} (written on inject),
    while_config {key: value} (condition only), change_ref, ramp_s,
    capacity_factor (final), extra_latency_ms, error_ratio,
    memory_leak_mb_per_s, age_from_restart (a restart resets the leak).
    """

    target_type = "nf"

    def on_inject(self, sim: Simulator) -> None:
        version = self.params.get("set_version")
        cfg: dict[str, str] = self.params.get("set_config") or {}
        for t in self.targets:
            nf = sim.nfs[t]
            if version:
                nf.set_version(sim.sim_time, str(version), self.ref())
                nf.restart(sim.sim_time)  # deploying a version restarts the pods
            for key, value in cfg.items():
                nf.set_config(sim.sim_time, key, str(value), self.ref())

    def active(self, sim: Simulator) -> bool:
        version = self.params.get("set_version")
        cfg: dict[str, str] = {
            **(self.params.get("while_config") or {}),
            **(self.params.get("set_config") or {}),
        }
        for t in self.targets:
            nf = sim.nfs[t]
            if version and nf.version != str(version):
                return False
            if any(nf.config.get(k) != str(v) for k, v in cfg.items()):
                return False
        return True

    def apply(self, sim: Simulator) -> None:
        p = self.params
        for t in self.targets:
            nf = sim.nfs[t]
            age = self.age(sim)
            if p.get("age_from_restart"):
                age = min(age, sim.sim_time - nf.started_at)
            r = self.ramp(age)
            cf = float(p.get("capacity_factor", 1.0))
            nf.capacity_factor *= 1.0 - (1.0 - cf) * r
            nf.extra_latency_ms += float(p.get("extra_latency_ms", 0.0)) * r
            err = float(p.get("error_ratio", 0.0)) * r
            nf.error_ratio = 1.0 - (1.0 - nf.error_ratio) * (1.0 - err)
            nf.extra_memory_mb += float(p.get("memory_leak_mb_per_s", 0.0)) * age


@register("link_degradation")
class LinkDegradation(Injector):
    """Degraded transport (e.g. a bad route): loss, latency, NG resets.

    params: set_route, change_ref, ramp_s, loss_ratio (final), extra_latency_ms,
    ng_reset {loss_threshold, mean_interval_s, fraction, window_s}.
    """

    target_type = "link"

    def on_inject(self, sim: Simulator) -> None:
        route = self.params.get("set_route")
        if route:
            for t in self.targets:
                sim.links[t].set_config(sim.sim_time, "route", str(route), self.ref())

    def active(self, sim: Simulator) -> bool:
        route = self.params.get("set_route")
        if not route:
            return True
        return all(sim.links[t].config.get("route") == str(route) for t in self.targets)

    def apply(self, sim: Simulator) -> None:
        p = self.params
        r = self.ramp(self.age(sim))
        loss = float(p.get("loss_ratio", 0.0)) * r
        reset: dict[str, float] = p.get("ng_reset") or {}
        for t in self.targets:
            link = sim.links[t]
            link.loss_ratio = 1.0 - (1.0 - link.loss_ratio) * (1.0 - loss)
            link.extra_latency_ms += float(p.get("extra_latency_ms", 0.0)) * r
            if (
                reset
                and link.interface == "N2"
                and loss >= float(reset.get("loss_threshold", 1.0))
                and sim.rng.random() < sim.tick_s / float(reset.get("mean_interval_s", 120.0))
            ):
                sim.ng_reset(
                    t, float(reset.get("fraction", 0.05)), float(reset.get("window_s", 30.0))
                )


@register("context_loss")
class ContextLoss(Injector):
    """UE contexts lost at once (e.g. AMF restart or rollback): UEs re-register.

    params: fraction, window_s, gnb (optional). Clears after the window.
    """

    target_type = "any"

    def on_inject(self, sim: Simulator) -> None:
        fraction = float(self.params.get("fraction", 0.5))
        window = float(self.params.get("window_s", 60.0))
        gnb = self.params.get("gnb")
        moved = sim.force_reregistration(fraction, window, str(gnb) if gnb else None)
        self.instance.params["ues"] = moved

    def active(self, sim: Simulator) -> bool:
        return self.age(sim) < float(self.params.get("window_s", 60.0))

    def cleared_by(self, sim: Simulator) -> str | None:
        return "expired"
