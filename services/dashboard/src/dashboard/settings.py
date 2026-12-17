"""Settings: config/default.yaml, MVRCA_ENV profile, DASH_* environment."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel

from mvrca_common.config import load_settings

ENV_PREFIX = "DASH"


class DashboardSettings(BaseModel):
    log_level: str = "INFO"
    title: str = "mvrca-5g"
    game_master_url: str = "http://localhost:8200"
    host: str = "0.0.0.0"
    port: int = 8080
    poll_s: float = 1.0
    grafana_url: str = ""


def default_config_dir() -> Path:
    env = os.environ.get("DASH_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "config"


def load(environ: dict[str, str] | None = None) -> DashboardSettings:
    return load_settings(DashboardSettings, default_config_dir(), ENV_PREFIX, environ)
