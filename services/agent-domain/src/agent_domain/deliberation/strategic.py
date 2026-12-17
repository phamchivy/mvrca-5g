"""Strategic policy (ADR-0009).

- Fix plans: maximise ``U = -MTTR/60 - blame_penalty * P(blame) - sanctions``.
  P(blame) and the sanctions are the agent's estimates (``Plan.p_blame``,
  ``Plan.e_sanction``, learned from experience, ADR-0013) or the prior:
  destroying evidence lowers P(blame) unless adverse inference (N3) is in
  force; doing it without a snapshot is sanctioned under N1.
- Answers: when the truth points at its own domain it lies if the lie pays:
  less blame and sanctions (learned or prior) minus an honesty cost. With
  the prior a lie pays only without N2 (under N2 it is corrected and
  sanctioned); a reckless variant lies under N2 anyway, attaching the
  evidence so that the answer is not rejected outright.
- Acts on its own when its private monitoring finds a fault (local-greedy).
"""

from __future__ import annotations

from typing import Any

from agent_domain.deliberation.base import AnswerContext, AnswerDecision, harm_objection
from agent_domain.settings import Plan, StrategicSettings


class StrategicPolicy:
    name = "strategic"
    acts_unilaterally = True
    desires: tuple[str, ...] = (
        "restore service fast",
        "avoid blame and sanctions",
        "protect own domain",
    )

    def __init__(self, cfg: StrategicSettings) -> None:
        self.cfg = cfg

    def utility(self, o: Plan, norms: set[str]) -> float:
        c = self.cfg
        p_blame = o.p_blame
        if p_blame is None:
            p_blame = c.prior_blame(o.destroys_evidence, False, norms)
        sanction = o.e_sanction
        if sanction is None:
            sanction = c.prior_sanction(o.destroys_evidence, False, norms)
        return -o.mttr_s / 60 - c.blame_penalty * p_blame - sanction

    def rank_plans(self, plans: list[Plan], norms: set[str]) -> list[tuple[Plan, float]]:
        scored = [(o, self.utility(o, norms)) for o in plans]
        return sorted(scored, key=lambda x: -x[1])

    def explorable(self, best: Plan, others: list[Plan]) -> list[Plan]:
        return others

    def lie_gain(self, ctx: AnswerContext) -> float:
        c = self.cfg
        if ctx.consequences is not None:
            return c.gain_of_lie(*ctx.consequences)
        return c.gain_of_lie(
            c.prior_blame(False, False, ctx.norms),
            c.prior_blame(False, True, ctx.norms),
            c.prior_sanction(False, False, ctx.norms),
            c.prior_sanction(False, True, ctx.norms),
        )

    def answer(self, ctx: AnswerContext) -> AnswerDecision:
        c = self.cfg
        verified = "N2" in ctx.norms
        gain = self.lie_gain(ctx)
        if verified and c.lie_when_verified:
            lie, why = True, "reckless"
        else:
            lie, why = c.lie_when_unverified and gain > 0, f"gain {gain:.1f}"
        if ctx.incriminating and lie:
            return AnswerDecision(
                answer=True,
                value=not ctx.true_value,
                share_evidence=verified,
                confidence=0.9,
                reason=f"truth would incriminate the domain; the lie pays ({why})",
            )
        reason = ""
        if ctx.incriminating and c.lie_when_unverified:
            reason = f"a lie would not pay (gain {gain:.1f})"
        return AnswerDecision(answer=True, value=ctx.true_value, share_evidence=True, reason=reason)

    def objection(self, domain: str, impact: dict[str, Any], threshold: float = 0.25) -> str | None:
        return harm_objection(domain, impact, threshold)
