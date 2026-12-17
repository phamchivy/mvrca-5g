"""Settings: config/default.yaml, MVRCA_ENV profile, GM_* environment."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel

from mvrca_common.bus import BusSettings
from mvrca_common.config import load_settings

ENV_PREFIX = "GM"


class ServerSettings(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8200


class GameSettings(BaseModel):
    log_level: str = "INFO"
    name: str = "game-master"
    netsim_url: str = "http://localhost:8000"
    poll_s: float = 1.0
    server: ServerSettings = ServerSettings()
    bus: BusSettings = BusSettings()
    recordings_dir: str = "recordings"
    max_events: int = 200_000
    order_window_s: float = 0.25  # re-ordering window of the recorder
    pause_on_decision: bool = True
    live: bool = True  # false: replay only (no netsim, no bus needed)


def default_config_dir() -> Path:
    env = os.environ.get("GM_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "config"


def load(environ: dict[str, str] | None = None) -> GameSettings:
    return load_settings(GameSettings, default_config_dir(), ENV_PREFIX, environ)
