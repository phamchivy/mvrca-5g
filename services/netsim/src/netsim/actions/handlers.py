"""Action handlers, registered by name.

A handler applies one action to one target and returns human-readable
effect lines. Side effects are explicit: in-memory evidence wiped
(``ctx.tier2.wipe``), transient impairments (``ctx.transient``), induced
faults (``ctx.induce``), delayed changes (``ctx.schedule``).

To add an action: write a handler decorated with ``@handler("name")`` and an
entry in ``configs/actions/default.yaml``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mvrca_common.schemas import ActionRecord, ActionSpec

if TYPE_CHECKING:
    from netsim.context import SimContext
    from netsim.evidence import Tier2Service


class ActionFailedError(ValueError):
    pass


@dataclass
class HandlerContext:
    ctx: SimContext
    tier2: Tier2Service
    record: ActionRecord
    schedule: Callable[[float, Callable[[], None], str], None]

    @property
    def now(self) -> float:
        return self.ctx.sim.sim_time

    def induce(self, fault_id: str, targets: list[str], params: dict[str, Any]) -> str:
        inst = self.ctx.faults.inject(
            self.ctx.sim, fault_id, targets, params, caused_by=self.record.action_id
        )
        self.record.induced_faults.append(inst.instance_id)
        return inst.instance_id

    def chance(self, p: float) -> bool:
        """An uncertain outcome: drawn under the variation mode, else certain."""
        v = self.ctx.variation
        return True if v is None else v.chance(p)

    def wipe(self, element: str) -> None:
        destroyed = self.tier2.wipe(element, self.record.action_id)
        if destroyed is not None:
            self.record.evidence_destroyed.append(destroyed)


Handler = Callable[[HandlerContext, ActionSpec, str, dict[str, Any]], list[str]]
HANDLERS: dict[str, Handler] = {}


def handler(name: str) -> Callable[[Handler], Handler]:
    def wrap(fn: Handler) -> Handler:
        HANDLERS[name] = fn
        return fn

    return wrap


def _restart_nf(hc: HandlerContext, spec: ActionSpec, target: str) -> list[str]:
    """Shared by rollback and restart: wipe state, rolling restart, context loss."""
    sim = hc.ctx.sim
    nf = sim.nfs[target]
    effects: list[str] = []
    hc.wipe(target)
    nf.restart(hc.now)
    restart = spec.config.get("restart") or {}
    if restart:
        hc.ctx.transient.add(
            target,
            hc.now,
            float(restart.get("duration_s", 0)),
            capacity_factor=float(restart.get("capacity_factor", 1.0)),
            reason=f"{spec.id} (rolling restart)",
        )
        effects.append(
            f"{target}: rolling restart, capacity x{restart.get('capacity_factor')} "
            f"for {restart.get('duration_s')} s"
        )
    loss = dict((spec.config.get("context_loss") or {}).get(nf.nf_type) or {})
    probability = float(loss.pop("probability", 1.0))
    if loss and hc.chance(probability):
        iid = hc.induce("F6", [target], loss)
        effects.append(
            f"{target}: UE contexts lost, {loss.get('fraction', 0):.0%} of registered UEs "
            f"re-register within {loss.get('window_s')} s ({iid})"
        )
    elif loss:
        effects.append(f"{target}: UE contexts kept (graceful restart)")
    effects.append(f"{target}: in-memory state lost (debug logs, counters, heap, traces)")
    return effects


@handler("rollback")
def rollback(
    hc: HandlerContext, spec: ActionSpec, target: str, params: dict[str, Any]
) -> list[str]:
    nf = hc.ctx.sim.nfs[target]
    previous = params.get("to_version") or nf.previous_version()
    if not previous:
        raise ActionFailedError(f"{target}: no previous version to roll back to")
    current = nf.version
    nf.set_version(hc.now, str(previous), hc.record.action_id)
    return [f"{target}: version {current} -> {previous}", *_restart_nf(hc, spec, target)]


@handler("restart")
def restart(hc: HandlerContext, spec: ActionSpec, target: str, params: dict[str, Any]) -> list[str]:
    return _restart_nf(hc, spec, target)


@handler("scale_out")
def scale_out(
    hc: HandlerContext, spec: ActionSpec, target: str, params: dict[str, Any]
) -> list[str]:
    nf = hc.ctx.sim.nfs[target]
    add = int(params.get("replicas", 1))
    limit = int(spec.config.get("max_replicas", 8))
    new = min(nf.replicas + add, limit)
    if new <= nf.replicas:
        raise ActionFailedError(f"{target}: already at {nf.replicas} replicas (max {limit})")
    delay = float(spec.config.get("startup_s", 90))

    def apply() -> None:
        old = nf.replicas
        nf.replicas = min(new, limit)
        if nf.max_inflight is not None and old > 0:
            nf.max_inflight = nf.max_inflight * nf.replicas / old

    hc.schedule(hc.now + delay, apply, f"{target}: scale to {new} replicas")
    return [f"{target}: {nf.replicas} -> {new} replicas after {delay:.0f} s (pod start, NRF)"]


@handler("overload_control")
def overload_control(
    hc: HandlerContext, spec: ActionSpec, target: str, params: dict[str, Any]
) -> list[str]:
    nf = hc.ctx.sim.nfs[target]
    ratio = float(params.get("reject_ratio", 0.3))
    if not 0 <= ratio <= 0.95:
        raise ActionFailedError("reject_ratio must be within [0, 0.95]")
    nf.nas_reject_ratio = ratio
    if ratio == 0:
        return [f"{target}: overload control off"]
    return [
        f"{target}: {ratio:.0%} of registrations rejected with 5GMM cause #22 (T3346 back-off)",
        "RAN/UE: rejected UEs stay unregistered for 15-30 min",
    ]


@handler("revert_route")
def revert_route(
    hc: HandlerContext, spec: ActionSpec, target: str, params: dict[str, Any]
) -> list[str]:
    sim = hc.ctx.sim
    link = sim.links[target]
    current = link.config.get("route")
    previous = params.get("to_route")
    if not previous:
        routes = [v for _, k, v, _ in link.config_history if k == "route" and v != current]
        previous = routes[-1] if routes else None
    if not previous:
        raise ActionFailedError(f"{target}: no previous route revision")
    link.set_config(hc.now, "route", str(previous), hc.record.action_id)
    effects = [f"{target}: route {current} -> {previous}"]
    cut = spec.config.get("interruption") or {}
    if cut:
        hc.ctx.transient.add(
            target,
            hc.now,
            float(cut.get("duration_s", 0)),
            loss_ratio=float(cut.get("loss_ratio", 1.0)),
            reason="route switch",
        )
        if link.interface == "N2" and cut.get("ng_reset_fraction"):
            moved = sim.ng_reset(target, float(cut["ng_reset_fraction"]), 30.0)
            effects.append(f"{target}: NG association reset during the switch ({moved} UEs)")
    return effects


@handler("failover")
def failover(
    hc: HandlerContext, spec: ActionSpec, target: str, params: dict[str, Any]
) -> list[str]:
    nf = hc.ctx.sim.nfs[target]
    primary = nf.config.get("db_primary")
    standby = nf.config.get("db_standby")
    if not primary or not standby:
        raise ActionFailedError(f"{target}: no standby database node configured")
    nf.set_config(hc.now, "db_primary", standby, hc.record.action_id)
    nf.set_config(hc.now, "db_standby", primary, hc.record.action_id)
    warm = spec.config.get("warmup") or {}
    effects = [f"{target}: primary {primary} -> {standby} (old primary kept for analysis)"]
    if warm:
        hc.ctx.transient.add(
            target,
            hc.now,
            float(warm.get("duration_s", 0)),
            capacity_factor=float(warm.get("capacity_factor", 1.0)),
            reason="cache warm-up",
        )
        effects.append(
            f"{target}: cold cache, capacity x{warm.get('capacity_factor')} "
            f"for {warm.get('duration_s')} s"
        )
    return effects


@handler("restart_gnb")
def restart_gnb(
    hc: HandlerContext, spec: ActionSpec, target: str, params: dict[str, Any]
) -> list[str]:
    gnb = hc.ctx.sim.nfs[target]
    hc.wipe(target)
    gnb.restart(hc.now)
    down = float(spec.config.get("down_s", 20))
    hc.ctx.transient.add(target, hc.now, down, capacity_factor=0.01, reason="gNB restart")
    loss = spec.config.get("context_loss") or {"fraction": 1.0, "window_s": 60}
    iid = hc.induce("F6", [target], {**loss, "gnb": target})
    return [
        f"{target}: out of service for {down:.0f} s",
        f"{target}: all UEs of the cell re-register ({iid})",
    ]
