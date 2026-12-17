"""A running scenario: timed fault/change injections relative to its start."""

from __future__ import annotations

from typing import Any

from mvrca_common.schemas import ScenarioEvent, ScenarioSpec


class ScenarioRun:
    def __init__(
        self, spec: ScenarioSpec, started_at: float, modes: dict[str, Any] | None = None
    ) -> None:
        self.spec = spec
        self.started_at = started_at
        # agent modes (types, norms, remediation); not ground truth
        self.modes: dict[str, Any] = {**spec.modes, **(modes or {})}
        self.pending: list[ScenarioEvent] = sorted(spec.events, key=lambda e: e.at_s)
        self.fired: list[tuple[float, ScenarioEvent, str]] = []  # (time, event, instance id)

    def due(self, t: float) -> list[ScenarioEvent]:
        out: list[ScenarioEvent] = []
        while self.pending and self.started_at + self.pending[0].at_s <= t + 1e-9:
            out.append(self.pending.pop(0))
        return out

    def elapsed(self, t: float) -> float:
        return t - self.started_at

    def finished(self, t: float) -> bool:
        return self.elapsed(t) >= self.spec.duration_s
