"""Smoke tests for the repository layout and shared configuration files."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]

SERVICES = [
    "netsim",
    "agent-domain",
    "agent-coordinator",
    "norm-monitor",
    "llm-gateway",
    "game-master",
    "dashboard",
]


def test_version_is_semver() -> None:
    parts = (ROOT / "VERSION").read_text().strip().split(".")
    assert len(parts) == 3
    assert all(p.isdigit() for p in parts)


@pytest.mark.parametrize("service", SERVICES)
def test_service_directory_exists(service: str) -> None:
    assert (ROOT / "services" / service).is_dir()


@pytest.mark.parametrize(
    "folder", ["topology", "faults", "actions", "scenarios", "norms", "likelihood"]
)
def test_config_folders_exist(folder: str) -> None:
    assert (ROOT / "configs" / folder).is_dir()


def test_yaml_files_parse() -> None:
    files = [p for p in ROOT.rglob("*.y*ml") if ".venv" not in p.parts]
    assert files, "expected at least one YAML file"
    for path in files:
        with path.open() as fh:
            list(yaml.safe_load_all(fh))
