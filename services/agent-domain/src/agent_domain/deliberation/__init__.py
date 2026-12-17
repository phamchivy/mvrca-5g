from agent_domain.deliberation.base import AnswerContext, AnswerDecision, Policy
from agent_domain.deliberation.cooperative import CooperativePolicy
from agent_domain.deliberation.llm import LlmPolicy
from agent_domain.deliberation.strategic import StrategicPolicy
from agent_domain.settings import StrategicSettings

__all__ = [
    "AnswerContext",
    "AnswerDecision",
    "CooperativePolicy",
    "LlmPolicy",
    "Policy",
    "StrategicPolicy",
    "make_policy",
]


def make_policy(kind: str, strategic: StrategicSettings | None = None) -> Policy:
    if kind == "cooperative":
        return CooperativePolicy()
    if kind == "strategic":
        return StrategicPolicy(strategic or StrategicSettings())
    if kind == "llm":  # decisions by a language model, strategic preferences (ADR-0014)
        return LlmPolicy(strategic or StrategicSettings())
    raise ValueError(f"unknown deliberation {kind!r}")
