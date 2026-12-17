"""Seeded variation of a run (scenario mode ``variation``, ADR-0012).

Without it a seed changes only the UE dynamics; the faults, the outcome of
actions and the tier-2 readings are the configured values. With it:

- **fault severity**: each catalogue fault samples the parameters listed in
  its ``vary`` (``param: [low, high]``, uniform) when it is injected;
- **action outcomes**: each action applies its ``vary`` to its handler
  configuration (dotted paths, ``[low, high]`` uniform or a fixed value),
  e.g. the probability that a rollback loses UE contexts (F6);
- **measurement noise**: numeric readings of tier-2 evidence get
  multiplicative noise (``tier2.noise_cv``), before the evidence is hashed.

The variation has its own random stream (seeded by the run's seed), so the
UE dynamics of a seed do not depend on how often it is drawn.
"""

from __future__ import annotations

import copy
from typing import Any

import numpy as np

STREAM = 0x5EED

# readings that are identifiers, times or counts, not measurements
EXEMPT = frozenset(
    {
        "t",
        "created_at",
        "ng_resets",
        "replicas",
        "worker_pool",
        "heap_limit_mb",
        "uptime_s",
        "route",
        "version",
    }
)
BOUNDED = ("ratio", "share", "cpu", "busy")  # keys of values within [0, 1]


class Variation:
    def __init__(self, seed: int, noise_cv: float = 0.0) -> None:
        self.seed = seed
        self.noise_cv = noise_cv
        self.rng = np.random.default_rng([seed, STREAM])

    def value(self, spec: Any) -> Any:
        """``[low, high]``: uniform draw (integers stay integers); else as is."""
        if isinstance(spec, list | tuple) and len(spec) == 2:
            lo, hi = spec
            if isinstance(lo, int) and isinstance(hi, int):
                return int(self.rng.integers(lo, hi + 1))
            return float(self.rng.uniform(float(lo), float(hi)))
        return spec

    def chance(self, p: float) -> bool:
        return p >= 1.0 or bool(self.rng.random() < p)

    def params(self, base: dict[str, Any], vary: dict[str, Any], keep: set[str]) -> dict[str, Any]:
        """Fault parameters: varied unless given explicitly (``keep``)."""
        out = dict(base)
        for key, spec in vary.items():
            if key not in keep:
                out[key] = self.value(spec)
        return out

    def config(self, base: dict[str, Any], vary: dict[str, Any]) -> dict[str, Any]:
        """Action configuration with dotted paths replaced, e.g.
        ``context_loss.AMF.probability``."""
        out = copy.deepcopy(base)
        for path, spec in vary.items():
            node = out
            *parents, leaf = path.split(".")
            for p in parents:
                node = node.setdefault(p, {})
            node[leaf] = self.value(spec)
        return out

    def noisy(self, data: Any, key: str = "") -> Any:
        """Multiplicative measurement noise on numeric readings."""
        if self.noise_cv <= 0:
            return data
        if isinstance(data, dict):
            return {k: v if k in EXEMPT else self.noisy(v, k) for k, v in data.items()}
        if isinstance(data, list):
            return [self.noisy(v, key) for v in data]
        if isinstance(data, bool) or not isinstance(data, int | float):
            return data
        x = float(data) * float(self.rng.lognormal(0.0, self.noise_cv))
        if any(b in key for b in BOUNDED):
            x = min(max(x, 0.0), 1.0)
        return round(x, 3)
