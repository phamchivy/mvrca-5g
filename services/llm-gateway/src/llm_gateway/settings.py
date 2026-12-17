"""llm-gateway settings (config/default.yaml, profile, LLMGW_* env)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from mvrca_common.config import load_settings

ENV_PREFIX = "LLMGW"
Mode = Literal["live", "cached", "replay", "offline"]


class ServerSettings(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8100


class CacheSettings(BaseModel):
    path: str = "data/llm-cache.sqlite"


class LimitSettings(BaseModel):
    max_concurrency: int = Field(default=4, ge=1)
    requests_per_minute: float = Field(default=120, gt=0)
    retries: int = Field(default=2, ge=0)  # extra attempts after a failed model call
    retry_backoff_s: float = Field(default=5.0, ge=0)  # doubled after each attempt


class GatewaySettings(BaseModel):
    log_level: str = "INFO"
    server: ServerSettings = ServerSettings()
    mode: Mode = "cached"
    default_model: str = "glm-4.7-cc"
    models_dir: str = "models"
    prompts_dir: str = "prompts"
    cache: CacheSettings = CacheSettings()
    limits: LimitSettings = LimitSettings()


def default_config_dir() -> Path:
    env = os.environ.get("LLMGW_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "config"


def load(environ: dict[str, str] | None = None) -> GatewaySettings:
    return load_settings(GatewaySettings, default_config_dir(), ENV_PREFIX, environ)
