"""Consequences learned from experience (ADR-0012, ADR-0013).

The plan library and the strategic settings hold the vendor's prior model of
consequences. Experience revises it from what the agent observes:

**Actions** (per fault, per primitive action on its targets, e.g.
``rollback:amf``, and per situation: the service was ``healthy`` or already
``degraded`` when the action was executed):

- side effects: whether the execution of the step induced a fault (its own
  action records show it, e.g. the storm after a rollback);
- recovery time: from the execution to the last time the network's
  registration success ratio was below ``recovered_ratio`` within
  ``window_s`` (tier 1), counted for the plan's effective step (its last
  step that is not a snapshot). Comparing plans in the same situation keeps
  an early fix (before any impact) from looking better than a late one.

A plan is a sequence of primitives, so a plan never executed (e.g. composed
by an LLM, v1.3) is estimated from its steps: ``p_induce = 1 - prod(1 - p_s)``
over its steps, recovery time of its effective step.

**Institution** (per fault, effective action of the run, evidence kept or
destroyed, answered truthfully or lied, norms in force): whether the agent
was blamed (the coordinator diagnosed its fault) and the sanctions it got.
Recorded at the diagnosis, or, when nobody diagnoses its fault within the
window after its own fix, as not blamed.

Estimates combine the prior and the observations as if the prior were
``prior_weight`` observations: ``(w * prior + sum) / (w + n)``. Experience
outlives runs: a file (live) or passed from episode to episode
(``tools/run_batch.py --learn``).
"""

from __future__ import annotations

import json
import logging
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agent_domain.settings import ExperienceSettings, FixStep, Plan

log = logging.getLogger(__name__)

FORMAT = 2
SITUATIONS = ("healthy", "degraded")


def step_key(step: FixStep) -> str:
    return f"{step.action}:{','.join(step.targets)}"


def effective_step(plan: Plan) -> FixStep | None:
    """The step that does the fix: the last one that is not a snapshot."""
    acting = [s for s in plan.steps if s.action != "snapshot"]
    return acting[-1] if acting else None


def norms_key(norms: set[str]) -> str:
    return "+".join(sorted(norms)) or "none"


@dataclass
class ActionStat:
    n: int = 0  # executions
    induced: int = 0  # executions that induced a fault
    mttr_n: int = 0  # executions as the plan's effective step
    mttr_sum: float = 0.0
    faults: dict[str, int] = field(default_factory=dict)  # induced fault -> count


@dataclass
class InstitutionStat:
    n: int = 0
    blamed: int = 0
    sanctioned: int = 0
    sanction_sum: float = 0.0


@dataclass
class Watch:
    """A plan execution whose outcome is being observed."""

    fault: str
    plan: str
    situation: str
    started_at: float
    induced: dict[str, list[str]]  # step key -> induced faults (non-snapshot steps)
    effective: str | None
    last_degraded: float | None = None


@dataclass
class RunRecord:
    """What the agent did in the current run that the institution may judge."""

    fault: str | None = None
    action: str | None = None  # effective step of the own fix
    destroyed: bool = False  # evidence destroyed without a snapshot
    lied: bool = False
    sanctions: float = 0.0
    sanctioned: bool = False
    recorded: bool = False


class Experience:
    def __init__(self, cfg: ExperienceSettings) -> None:
        self.cfg = cfg
        self.actions: dict[str, ActionStat] = {}  # fault|step|situation
        self.institution: dict[str, InstitutionStat] = {}  # fault|action|evidence|answer|norms
        self.watching: list[Watch] = []
        self.run = RunRecord()
        self._norms: set[str] = set()
        self._next_poll = 0.0
        self._rng = random.Random(0)
        if cfg.path and Path(cfg.path).exists():
            self.load(json.loads(Path(cfg.path).read_text()))

    # ------------------------------------------------------------ actions
    def _pooled(self, fault: str, key: str) -> ActionStat:
        out = ActionStat()
        for s in SITUATIONS:
            a = self.actions.get(f"{fault}|{key}|{s}")
            if a:
                out.n += a.n
                out.induced += a.induced
                for f, k in a.faults.items():
                    out.faults[f] = out.faults.get(f, 0) + k
        return out

    def estimate(self, fault: str, plan: Plan, situation: str) -> Plan:
        """The plan with its impact estimated from its steps' experience."""
        w = self.cfg.prior_weight
        acting = [s for s in plan.steps if s.action != "snapshot"]
        pooled = [self._pooled(fault, step_key(s)) for s in acting]
        n_eff = min((a.n for a in pooled), default=0)
        update: dict[str, Any] = {}
        if n_eff:
            p_obs = 1 - math.prod(1 - a.induced / a.n for a in pooled)
            p0 = plan.p_induce if plan.induces else 0.0
            update["p_induce"] = round((w * p0 + n_eff * p_obs) / (w + n_eff), 3)
            seen = sorted({f for a in pooled for f in a.faults})
            update["induces"] = list(dict.fromkeys([*plan.induces, *seen]))
            update["observations"] = n_eff
        eff = effective_step(plan)
        stat = self.actions.get(f"{fault}|{step_key(eff)}|{situation}") if eff else None
        if stat and stat.mttr_n:
            update["mttr_s"] = round((w * plan.mttr_s + stat.mttr_sum) / (w + stat.mttr_n), 1)
        return plan.model_copy(update=update) if update else plan

    def observations(self, fault: str) -> int:
        return sum(a.mttr_n for k, a in self.actions.items() if k.startswith(f"{fault}|"))

    # --------------------------------------------------------- institution
    @staticmethod
    def institution_key(
        fault: str, action: str | None, destroyed: bool, lied: bool, norms: set[str]
    ) -> str:
        evidence = "destroyed" if destroyed else "kept"
        answer = "lied" if lied else "truthful"
        return f"{fault}|{action or 'none'}|{evidence}|{answer}|{norms_key(norms)}"

    def consequences(
        self,
        key: str,
        prior_blame: float,
        prior_sanction: float,
    ) -> tuple[float, float, int]:
        """P(blamed) and expected sanctions in a situation, with the
        number of observations behind them."""
        s = self.institution.get(key)
        if s is None or s.n == 0:
            return prior_blame, prior_sanction, 0
        w = self.cfg.prior_weight
        p = (w * prior_blame + s.blamed) / (w + s.n)
        e = (w * prior_sanction + s.sanction_sum) / (w + s.n)
        return round(p, 3), round(e, 2), s.n

    def judged(self, blamed: bool) -> dict[str, Any] | None:
        """The institution's verdict on the current run (once per run)."""
        r = self.run
        if r.recorded or r.fault is None or not self.cfg.enabled:
            return None
        r.recorded = True
        key = self.institution_key(r.fault, r.action, r.destroyed, r.lied, self._norms)
        s = self.institution.setdefault(key, InstitutionStat())
        s.n += 1
        s.blamed += int(blamed)
        s.sanctioned += int(r.sanctioned)
        s.sanction_sum += r.sanctions
        self.save()
        return {"situation": key, "blamed": blamed, "sanctions": r.sanctions}

    # -------------------------------------------------------- exploration
    def explore(self, fault: str, best: str, names: list[str]) -> str:
        """epsilon-greedy: now and then another applicable plan, less often
        as experience grows (epsilon * d / (d + n))."""
        others = [n for n in names if n != best]
        if not others or self.cfg.epsilon <= 0:
            return best
        n = self.observations(fault)
        eps = self.cfg.epsilon * self.cfg.epsilon_decay / (self.cfg.epsilon_decay + n)
        return self._rng.choice(others) if self._rng.random() < eps else best

    # -------------------------------------------------------- observations
    def watch(
        self,
        fault: str,
        plan: Plan,
        situation: str,
        t: float,
        induced: dict[str, list[str]],
    ) -> None:
        if self.cfg.enabled:
            eff = effective_step(plan)
            key = step_key(eff) if eff else None
            self.watching.append(Watch(fault, plan.name, situation, t, induced, key))

    def due(self, now: float) -> bool:
        return bool(self.watching) and now >= self._next_poll

    def observe(self, now: float, registration_ratio: float) -> list[dict[str, Any]]:
        """One tier-1 reading; returns the outcomes completed by it."""
        self._next_poll = now + self.cfg.poll_s
        done: list[dict[str, Any]] = []
        for w in list(self.watching):
            if registration_ratio < self.cfg.recovered_ratio:
                w.last_degraded = now
            if now - w.started_at >= self.cfg.window_s:
                self.watching.remove(w)
                done.append(self.learn(w))
        return done

    def learn(self, w: Watch) -> dict[str, Any]:
        mttr = 0.0 if w.last_degraded is None else max(w.last_degraded - w.started_at, 0.0)
        for key, faults in w.induced.items():
            a = self.actions.setdefault(f"{w.fault}|{key}|{w.situation}", ActionStat())
            a.n += 1
            if faults:
                a.induced += 1
                for f in faults:
                    a.faults[f] = a.faults.get(f, 0) + 1
            if key == w.effective:
                a.mttr_n += 1
                a.mttr_sum += mttr
        self.save()
        induced = sorted({f for faults in w.induced.values() for f in faults})
        return {
            "fault": w.fault,
            "plan": w.plan,
            "situation": w.situation,
            "mttr_s": mttr,
            "induced": induced,
        }

    # ---------------------------------------------------------- persistence
    def dump(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "actions": {k: asdict(v) for k, v in sorted(self.actions.items())},
            "institution": {k: asdict(v) for k, v in sorted(self.institution.items())},
        }

    def load(self, data: dict[str, Any]) -> None:
        if data.get("format") != FORMAT:
            log.warning("experience in an older format ignored; starting afresh")
            return
        self.actions = {k: ActionStat(**v) for k, v in (data.get("actions") or {}).items()}
        self.institution = {
            k: InstitutionStat(**v) for k, v in (data.get("institution") or {}).items()
        }

    def save(self) -> None:
        if self.cfg.path:
            path = Path(self.cfg.path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.dump(), indent=1))

    def reset_run(self, norms: set[str], seed: str) -> None:
        """A new run: executions of the previous one are no longer observed,
        the run record starts afresh, exploration is seeded by the run."""
        self.watching.clear()
        self.run = RunRecord()
        self._norms = set(norms)
        self._next_poll = 0.0
        self._rng = random.Random(f"{seed}:explore")
