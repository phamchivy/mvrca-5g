"""Naive-Bayes belief over fault hypotheses and value of information.

``P(feature = true | hypothesis)`` comes from Monte-Carlo calibration on the
simulator (``tools/calibrate.py``). Answers from an agent with trust ``tau``
are mixed with an uninformative answer:
``P'(v | h) = tau * P(v | h) + (1 - tau) / 2``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


def entropy(dist: Iterable[float]) -> float:
    return -sum(p * math.log2(p) for p in dist if p > 0)


class LikelihoodModel(BaseModel):
    hypotheses: list[str]
    features: dict[str, dict[str, float]] = Field(
        description="feature -> hypothesis -> P(feature = true | hypothesis)"
    )
    meta: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> LikelihoodModel:
        return cls.model_validate(json.loads(path.read_text()))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.model_dump(), indent=2, sort_keys=True) + "\n")

    def p(self, feature: str, value: bool, hypothesis: str, trust: float = 1.0) -> float:
        p_true = self.features[feature][hypothesis]
        p = p_true if value else 1.0 - p_true
        return trust * p + (1.0 - trust) * 0.5


class Belief:
    def __init__(self, model: LikelihoodModel, prior: dict[str, float] | None = None) -> None:
        self.model = model
        hs = model.hypotheses
        raw = prior or {h: 1.0 / len(hs) for h in hs}
        total = sum(raw.get(h, 0.0) for h in hs)
        self.p: dict[str, float] = {h: raw.get(h, 0.0) / total for h in hs}
        self.observed: list[tuple[str, bool, float]] = []

    def copy(self) -> Belief:
        b = Belief(self.model, dict(self.p))
        b.observed = list(self.observed)
        return b

    @property
    def entropy(self) -> float:
        return entropy(self.p.values())

    def top(self) -> tuple[str, float]:
        h = max(self.p, key=lambda k: self.p[k])
        return h, self.p[h]

    def _posterior(self, feature: str, value: bool, trust: float) -> dict[str, float]:
        unnorm = {h: p * self.model.p(feature, value, h, trust) for h, p in self.p.items()}
        z = sum(unnorm.values())
        return {h: v / z for h, v in unnorm.items()} if z > 0 else dict(self.p)

    def update(self, feature: str, value: bool, trust: float = 1.0) -> None:
        if feature not in self.model.features:
            return
        self.p = self._posterior(feature, value, trust)
        self.observed.append((feature, value, trust))

    def boost(self, hypotheses: set[str], factor: float) -> None:
        """Multiply the weight of some hypotheses (e.g. adverse inference)."""
        unnorm = {h: p * (factor if h in hypotheses else 1.0) for h, p in self.p.items()}
        z = sum(unnorm.values())
        if z > 0:
            self.p = {h: v / z for h, v in unnorm.items()}

    def prob_true(self, feature: str, trust: float = 1.0) -> float:
        return sum(p * self.model.p(feature, True, h, trust) for h, p in self.p.items())

    def expected_entropy(self, feature: str, trust: float = 1.0) -> float:
        p_true = self.prob_true(feature, trust)
        out = 0.0
        for value, pv in ((True, p_true), (False, 1.0 - p_true)):
            if pv > 0:
                out += pv * entropy(self._posterior(feature, value, trust).values())
        return out

    def voi(self, feature: str, trust: float = 1.0) -> float:
        """Expected information gain (bits) of observing ``feature``."""
        if feature not in self.model.features:
            return 0.0
        return max(self.entropy - self.expected_entropy(feature, trust), 0.0)
