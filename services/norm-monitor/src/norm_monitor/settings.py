"""Settings: config/default.yaml, MVRCA_ENV profile, NORMS_* environment."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from mvrca_common.bus import BusSettings
from mvrca_common.config import load_settings

ENV_PREFIX = "NORMS"


class NormSettings(BaseModel):
    log_level: str = "INFO"
    name: str = "norm-monitor"
    coordinator: str = "coordinator"
    netsim_url: str = "http://localhost:8000"
    poll_s: float = 1.0
    check_every_s: float = 5
    norms_file: str = "norms/default.yaml"  # definitions, relative to the repository configs/
    bus: BusSettings = BusSettings()
    agents: dict[str, str] = Field(default_factory=dict)
    sanctions: dict[str, float] = Field(default_factory=lambda: {"N1": 20.0, "N2": 20.0})

    @field_validator("sanctions")
    @classmethod
    def _norm_ids(cls, v: dict[str, float]) -> dict[str, float]:
        return {k.upper(): x for k, x in v.items()}  # env keys arrive lower-cased


def default_config_dir() -> Path:
    env = os.environ.get("NORMS_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "config"


def load(environ: dict[str, str] | None = None) -> NormSettings:
    return load_settings(NormSettings, default_config_dir(), ENV_PREFIX, environ)
