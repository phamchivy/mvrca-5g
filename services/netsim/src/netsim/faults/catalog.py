"""Load the fault catalogue (``configs/faults/*.yaml``) and scenarios
(``configs/scenarios/*.yaml``)."""

from __future__ import annotations

from pathlib import Path

from mvrca_common.config import load_yaml
from mvrca_common.schemas import FaultSpec, ScenarioSpec


def load_catalog(directory: Path) -> dict[str, FaultSpec]:
    catalog: dict[str, FaultSpec] = {}
    for path in sorted(directory.glob("*.yaml")):
        spec = FaultSpec.model_validate(load_yaml(path))
        if spec.id in catalog:
            raise ValueError(f"duplicate fault id {spec.id} in {path.name}")
        catalog[spec.id] = spec
    return catalog


def load_scenarios(directory: Path) -> dict[str, ScenarioSpec]:
    scenarios: dict[str, ScenarioSpec] = {}
    for path in sorted(directory.glob("*.yaml")):
        spec = ScenarioSpec.model_validate(load_yaml(path))
        if spec.scenario_id in scenarios:
            raise ValueError(f"duplicate scenario id {spec.scenario_id} in {path.name}")
        scenarios[spec.scenario_id] = spec
    return scenarios
