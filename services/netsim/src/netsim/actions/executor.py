"""Executes catalogue actions for a domain on the elements it owns."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from mvrca_common.schemas import ActionRecord, ActionSpec, EventType
from netsim.actions.handlers import HANDLERS, ActionFailedError, HandlerContext

if TYPE_CHECKING:
    from netsim.context import SimContext
    from netsim.engine import Simulator
    from netsim.evidence import Tier2Service


class ActionError(ValueError):
    pass


class ActionForbiddenError(ActionError):
    pass


class ActionExecutor:
    """Also an effect provider: runs delayed changes (e.g. scale-out) when due."""

    def __init__(self, ctx: SimContext, tier2: Tier2Service, specs: dict[str, ActionSpec]) -> None:
        self.ctx = ctx
        self.tier2 = tier2
        self.specs = specs
        self.log: list[ActionRecord] = []
        self._jobs: list[tuple[float, Callable[[], None], str]] = []
        self._seq = 0

    # ---------------------------------------------------------- scheduling
    def schedule(self, due: float, fn: Callable[[], None], what: str) -> None:
        self._jobs.append((due, fn, what))

    def pending(self) -> list[tuple[float, str]]:
        return [(due, what) for due, _, what in self._jobs]

    def apply(self, sim: Simulator) -> None:
        due = [j for j in self._jobs if j[0] <= sim.sim_time]
        if not due:
            return
        self._jobs = [j for j in self._jobs if j[0] > sim.sim_time]
        for _, fn, _ in due:
            fn()

    # ----------------------------------------------------------- execution
    def _check(self, spec: ActionSpec, domain: str, target: str) -> None:
        sim = self.ctx.sim
        try:
            owner = sim.element_domain(target)
        except KeyError as exc:
            raise ActionError(f"unknown element {target}") from exc
        if owner != domain:
            raise ActionForbiddenError(f"{target} is not owned by domain {domain}")
        cls = self.ctx.element_class(target)
        if cls != spec.applies_to:
            raise ActionError(f"{spec.id} applies to {spec.applies_to}, {target} is a {cls}")
        if cls == "nf" and spec.nf_types and sim.nfs[target].nf_type not in spec.nf_types:
            raise ActionError(f"{spec.id} does not apply to {sim.nfs[target].nf_type}")
        if cls == "link" and spec.interfaces and sim.links[target].interface not in spec.interfaces:
            raise ActionError(f"{spec.id} does not apply to {sim.links[target].interface} links")

    def execute(
        self,
        domain: str,
        action: str,
        targets: list[str],
        params: dict[str, Any] | None = None,
        actor: str | None = None,
    ) -> ActionRecord:
        spec = self.specs.get(action)
        if spec is None:
            raise ActionError(f"unknown action {action}")
        fn = HANDLERS.get(spec.handler or spec.id)
        if fn is None:
            raise ActionError(f"no handler registered for {spec.handler or spec.id}")
        if not targets:
            raise ActionError("no target")
        for t in targets:
            self._check(spec, domain, t)
        merged = {**spec.params, **(params or {})}
        variation = self.ctx.variation
        if variation is not None and spec.vary:  # sampled outcome of this execution
            spec = spec.model_copy(update={"config": variation.config(spec.config, spec.vary)})
        self._seq += 1
        record = ActionRecord(
            action_id=f"act-{self._seq:03d}",
            action=action,
            domain=domain,
            targets=list(targets),
            params=merged,
            actor=actor,
            sim_time=self.ctx.sim.sim_time,
        )
        hc = HandlerContext(self.ctx, self.tier2, record, self.schedule)
        try:
            for t in targets:
                record.effects.extend(fn(hc, spec, t, merged))
        except ActionFailedError as exc:
            raise ActionError(str(exc)) from exc
        self.log.append(record)
        self.ctx.emit(EventType.ACTION_EXECUTED, record.model_dump(mode="json"))
        return record
