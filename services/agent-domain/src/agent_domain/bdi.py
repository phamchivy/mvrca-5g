"""BDI elements of a domain agent (ADR-0011).

- **Beliefs** (:class:`Beliefs`): what the agent holds true about its own
  domain and the run: the elements it operates, the faults it owns, the
  institution in force (norms, remediation mode), tier-2 evidence it has
  read, snapshots it has committed, what it has fixed and which of its plans
  were rejected. Percepts (probe results, messages, the scenario) update it.
- **Desires**: the standing objectives of its policy (``Policy.desires``),
  e.g. restore service, protect the own domain, avoid blame.
- **Goals** (:class:`Goal`): achievement goals posted by events: a question
  to answer (P1), a fault to fix (a private check, a request or a call for
  proposals) and a proposal of another domain to review (P2).
- **Plans**: the plan library. Fix plans come from the domain profile
  (``plans:`` in ``config/<domain>.yaml``): trigger (the fault), context
  condition (:class:`PlanContext`), body (steps) and the agent's estimate of
  their impact. Answering and reviewing use built-in communicative plans
  (truth, lie, refuse; object, accept).
- **Intentions** (:class:`Intention`): a goal with the plan the agent has
  committed to, its stage and how it ended (achieved, failed, dropped). A
  rejected proposal drops the intention and the goal is deliberated again
  without that plan (reconsideration).

Deliberation (which applicable plan to pursue) is the policy's
(``agent_domain.deliberation``); the agent runs the cycle: percept ->
beliefs -> goal -> applicable plans -> choice (policy or player) ->
intention -> execution.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class GoalKind(StrEnum):
    ANSWER = "answer"  # respond to a P1 question about an own element
    FIX = "fix"  # remove a fault of the own domain
    REVIEW = "review"  # judge a P2 proposal of another domain


@dataclass(frozen=True)
class Goal:
    kind: GoalKind
    target: str  # question id, fault id or proposal id
    incident_id: str | None = None
    origin: str = ""  # the percept that posted it

    def label(self) -> str:
        return f"{self.kind.value}({self.target})"


class PlanContext(BaseModel):
    """Context condition of a plan: when it is applicable. Empty = always."""

    norms_in_force: list[str] = Field(default_factory=list)  # all of these in force
    norms_not_in_force: list[str] = Field(default_factory=list)  # none of these in force
    remediation: Literal["any", "local-greedy", "coordinated"] = "any"

    def holds(self, norms: set[str], remediation: str) -> bool:
        if not set(self.norms_in_force) <= norms:
            return False
        if set(self.norms_not_in_force) & norms:
            return False
        return self.remediation in ("any", remediation)


class IntentionStatus(StrEnum):
    ACTIVE = "active"
    ACHIEVED = "achieved"
    FAILED = "failed"
    DROPPED = "dropped"


@dataclass
class Intention:
    intention_id: str
    goal: Goal
    plan: str
    adopted_at: float
    status: IntentionStatus = IntentionStatus.ACTIVE
    stage: str = "adopted"
    ended_at: float | None = None
    note: str = ""
    trace: list[tuple[float, str]] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "intention_id": self.intention_id,
            "goal": self.goal.label(),
            "incident_id": self.goal.incident_id,
            "origin": self.goal.origin,
            "plan": self.plan,
            "status": self.status.value,
            "stage": self.stage,
            "adopted_at": self.adopted_at,
            "ended_at": self.ended_at,
            "note": self.note,
        }


class Intentions:
    """The agent's intentions of the current run, in adoption order."""

    def __init__(self, owner: str) -> None:
        self.owner = owner
        self.items: list[Intention] = []
        self._ids = itertools.count(1)

    def clear(self) -> None:
        self.items.clear()
        self._ids = itertools.count(1)

    def adopt(self, goal: Goal, plan: str, t: float) -> Intention:
        i = Intention(f"{self.owner}-i{next(self._ids):03d}", goal, plan, t)
        i.trace.append((t, f"adopted {plan} for {goal.label()}"))
        self.items.append(i)
        return i

    @staticmethod
    def advance(i: Intention, stage: str, t: float) -> None:
        i.stage = stage
        i.trace.append((t, stage))

    @staticmethod
    def end(i: Intention, status: IntentionStatus, t: float, note: str = "") -> None:
        i.status = status
        i.ended_at = t
        i.note = note
        i.trace.append((t, f"{status.value}{': ' + note if note else ''}"))

    def active(self, kind: GoalKind | None = None) -> list[Intention]:
        return [
            i
            for i in self.items
            if i.status == IntentionStatus.ACTIVE and (kind is None or i.goal.kind == kind)
        ]

    def find(self, kind: GoalKind, target: str, plan: str | None = None) -> Intention | None:
        """Latest intention for a goal (and plan), any status."""
        for i in reversed(self.items):
            if i.goal.kind == kind and i.goal.target == target and plan in (None, i.plan):
                return i
        return None

    def summary(self) -> list[dict[str, Any]]:
        return [i.summary() for i in self.items]


@dataclass
class Beliefs:
    """What the agent holds true; reset when a run starts."""

    domain: str
    vendor: str = ""
    owned: set[str] = field(default_factory=set)  # elements it operates
    own_faults: set[str] = field(default_factory=set)  # catalogue faults of its domain
    norms: set[str] = field(default_factory=set)  # institution in force
    remediation: str = "local-greedy"
    # (element, evidence kind) -> (time read, tier-2 evidence)
    evidence: dict[tuple[str, str], tuple[float, dict[str, Any]]] = field(default_factory=dict)
    snapshots: dict[str, dict[str, str]] = field(default_factory=dict)  # id -> kind -> evidence
    use_snapshot: dict[str, str] = field(default_factory=dict)  # wiped element -> snapshot
    fixed: dict[str, tuple[str, float]] = field(default_factory=dict)  # fault -> (plan, t)
    rejected: dict[str, set[str]] = field(default_factory=dict)  # incident -> plans
    suspected: dict[str, float] = field(default_factory=dict)  # fault -> since (private)
    next_check: dict[int, float] = field(default_factory=dict)  # self-check -> due

    def reset_run(self) -> None:
        self.evidence.clear()
        self.snapshots.clear()
        self.use_snapshot.clear()
        self.fixed.clear()
        self.rejected.clear()
        self.suspected.clear()
        self.next_check.clear()

    def forget_element(self, element: str) -> None:
        """The element's live state was wiped: cached readings are void."""
        self.evidence = {k: v for k, v in self.evidence.items() if k[0] != element}

    def summary(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "vendor": self.vendor,
            "norms": sorted(self.norms),
            "remediation": self.remediation,
            "evidence_read": sorted(f"{e}/{k}" for e, k in self.evidence),
            "snapshots": sorted(self.snapshots),
            "fixed": {f: p for f, (p, _) in self.fixed.items()},
            "rejected": {i: sorted(p) for i, p in self.rejected.items()},
            "suspected": sorted(self.suspected),
        }
