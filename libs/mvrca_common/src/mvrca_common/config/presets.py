"""Named presets for scenario modes (``configs/modes/default.yaml``)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from mvrca_common.config.loader import configs_dir, load_yaml


def load_presets(path: Path | None = None) -> dict[str, dict[str, Any]]:
    data = load_yaml(path or configs_dir() / "modes" / "default.yaml")
    return {"agents": dict(data.get("agents", {})), "regimes": dict(data.get("regimes", {}))}


def build_modes(
    agents: str | None = None,
    regime: str | None = None,
    players: list[str] | None = None,
    presets: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Modes override from preset names; unknown names raise ``KeyError``."""
    p = presets or load_presets()
    modes: dict[str, Any] = {}
    if agents:
        modes["agents"] = p["agents"][agents]
    if regime:
        modes.update(p["regimes"][regime])
    if players is not None:
        modes["players"] = list(players)
    return modes
