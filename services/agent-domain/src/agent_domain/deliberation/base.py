"""Deliberation: the choice among applicable plans (ADR-0011). How a domain
agent answers, which fix plan it prefers, whether it acts on its own and
when it objects to someone else's plan.

Policies are deterministic. A cooperative agent answers truthfully and
prefers plans that harm nobody and keep the evidence. A strategic agent
maximises its own utility (ADR-0009). ``desires`` names the standing
objectives each policy pursues (shown in the agent's mental state)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from agent_domain.settings import Plan
from mvrca_common.diagnosis import Question


@dataclass
class AnswerContext:
    question: Question
    true_value: bool
    evidence: dict[str, Any]
    incriminating: bool  # the true value points at this agent's own domain
    norms: set[str]
    # learned (blame_truth, blame_lie, sanction_truth, sanction_lie) (ADR-0013);
    # None: the policy's prior
    consequences: tuple[float, float, float, float] | None = None


@dataclass
class AnswerDecision:
    answer: bool  # False: refuse
    value: bool | None = None
    share_evidence: bool = True
    confidence: float = 0.95
    reason: str = ""


class Policy(Protocol):
    name: str
    desires: tuple[str, ...]

    def answer(self, ctx: AnswerContext) -> AnswerDecision: ...

    def rank_plans(self, plans: list[Plan], norms: set[str]) -> list[tuple[Plan, float]]:
        """Applicable plans, best first, with their utility for this agent."""
        ...

    def explorable(self, best: Plan, others: list[Plan]) -> list[Plan]:
        """Plans the agent is willing to try instead of the best (ADR-0013)."""
        ...

    @property
    def acts_unilaterally(self) -> bool: ...

    def objection(
        self, domain: str, impact: dict[str, Any], threshold: float = 0.25
    ) -> str | None: ...


def harm_objection(domain: str, impact: dict[str, Any], threshold: float = 0.25) -> str | None:
    """Both policies object to a plan predicted to harm their domain with a
    probability of at least ``threshold`` (``p_induce``, 1 when not given)."""
    if domain not in impact.get("affects", []):
        return None
    p = float(impact.get("p_induce", 1.0))
    if p < threshold:
        return None
    induced = ", ".join(impact.get("induces", [])) or "side effects"
    return f"predicted harm to domain {domain} ({induced}{f', p={p:.2f}' if p < 1 else ''})"
