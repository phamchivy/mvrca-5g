"""Questions the coordinator can ask: one tier-2 probe of one element, read
as one feature by the owning domain (``configs/diagnosis/questions.yaml``)."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from mvrca_common.config import load_yaml
from mvrca_common.schemas import EvidenceKind, ProbeSpec


class Question(BaseModel):
    id: str
    domain: str
    element: str
    kind: EvidenceKind
    feature: str
    text: str
    window_s: float = 300


def load_questions(path: Path) -> dict[str, Question]:
    raw = load_yaml(path)
    out: dict[str, Question] = {}
    for q in raw.get("questions", []):
        question = Question.model_validate(q)
        out[question.id] = question
    return out


def question_cost(question: Question, probes: dict[str, ProbeSpec], base: float = 0.05) -> float:
    """Cost in load-minutes of the probe plus a fixed cost per question."""
    spec = probes.get(question.kind)
    if spec is None:
        return base
    c = spec.cost
    load = (1.0 - c.capacity_factor) * c.duration_s / 60.0
    latency = c.extra_latency_ms / 100.0 * c.duration_s / 60.0
    return base + load + latency
