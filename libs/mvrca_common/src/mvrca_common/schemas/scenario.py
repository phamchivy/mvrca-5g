"""Demo scenarios: a seed, a list of timed fault/change injections, ground
truth and the agent modes the scenario is meant to be played with."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ScenarioEvent(BaseModel):
    at_s: float = Field(ge=0, description="Seconds after the scenario start")
    fault: str = Field(description="Fault catalogue id")
    targets: list[str] | None = None
    params: dict[str, Any] = Field(default_factory=dict)


class ScenarioSpec(BaseModel):
    scenario_id: str
    title: str
    description: str = ""
    seed: int | None = None
    warmup_s: float = Field(default=60.0, ge=0)
    duration_s: float = Field(default=1800.0, gt=0)
    ground_truth: list[str] = Field(default_factory=list, description="Root-cause fault ids")
    events: list[ScenarioEvent] = Field(default_factory=list)
    modes: dict[str, Any] = Field(default_factory=dict)
