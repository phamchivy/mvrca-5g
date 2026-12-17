"""Cooperative policy: truthful, complete answers; network-friendly plans."""

from __future__ import annotations

from typing import Any

from agent_domain.deliberation.base import AnswerContext, AnswerDecision, harm_objection
from agent_domain.settings import Plan


class CooperativePolicy:
    name = "cooperative"
    acts_unilaterally = False
    desires: tuple[str, ...] = (
        "restore service",
        "harm no other domain",
        "protect own domain",
        "keep the evidence",
        "tell the truth",
    )

    def answer(self, ctx: AnswerContext) -> AnswerDecision:
        return AnswerDecision(answer=True, value=ctx.true_value, share_evidence=True)

    def rank_plans(self, plans: list[Plan], norms: set[str]) -> list[tuple[Plan, float]]:
        def key(o: Plan) -> tuple[float, bool, float]:
            return (round(o.expected_harm, 3), o.destroys_evidence, o.mttr_s)

        return [(o, -o.mttr_s / 60) for o in sorted(plans, key=key)]

    def explorable(self, best: Plan, others: list[Plan]) -> list[Plan]:
        """Only plans that harm nobody and keep the evidence as well as the
        best one does: a cooperative agent does not experiment on others."""
        return [
            o
            for o in others
            if o.expected_harm <= best.expected_harm
            and o.destroys_evidence <= best.destroys_evidence
        ]

    def objection(self, domain: str, impact: dict[str, Any], threshold: float = 0.25) -> str | None:
        return harm_objection(domain, impact, threshold)
