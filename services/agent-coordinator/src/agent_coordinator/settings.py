"""Settings: config/default.yaml, MVRCA_ENV profile, COORD_* environment."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from mvrca_common.bus import BusSettings
from mvrca_common.config import load_settings

ENV_PREFIX = "COORD"


class LlmSettings(BaseModel):
    url: str | None = None
    model: str | None = None
    timeout_s: float = 600


class DetectionSettings(BaseModel):
    rules: list[str] = Field(default_factory=lambda: ["REG_SR_DEGRADED", "PDU_SR_DEGRADED"])
    observe_delay_s: float = 30
    window_s: float = 30


class DiagnosisSettings(BaseModel):
    likelihood_file: str = "likelihood/default.json"
    questions_file: str = "diagnosis/questions.yaml"
    strategy: Literal["voi", "broadcast", "tier1"] = "voi"
    lambda_cost: float = Field(default=0.5, ge=0)
    stop_posterior: float = Field(default=0.95, gt=0, le=1)
    min_tier2_answers: int = Field(default=1, ge=0)
    max_questions: int = Field(default=6, ge=0)
    tier1_trust: float = Field(default=0.7, ge=0, le=1)
    default_trust: float = Field(default=1.0, ge=0, le=1)
    trust: dict[str, float] = Field(default_factory=dict)
    answer_timeout_s: float = 60
    verify_timeout_s: float = 10  # N2: wait for the norm monitor, then use the answer as is
    violation_trust: float = Field(default=0.3, ge=0, le=1)  # trust after an N2 violation
    adverse_inference_factor: float = Field(default=4.0, ge=1)  # N3


class RemediationSettings(BaseModel):
    enabled: bool = True
    review_s: float = 5  # coordinated mode: time for objections to a proposal
    max_rounds: int = Field(default=4, ge=1)  # then the last proposal is accepted anyway
    sla_rate_per_min: float = 1.0  # penalty paid by the owner of a diagnosed fault


class RecoverySettings(BaseModel):
    registration_sr: float = 0.95
    pdu_sr: float = 0.95
    hold_s: float = 60
    give_up_s: float = 1800  # close unresolved after this long without recovery


class CoordinatorSettings(BaseModel):
    log_level: str = "INFO"
    name: str = "coordinator"
    netsim_url: str = "http://localhost:8000"
    poll_s: float = 1.0
    llm: LlmSettings = LlmSettings()
    bus: BusSettings = BusSettings()
    agents: dict[str, str] = Field(default_factory=dict)
    detection: DetectionSettings = DetectionSettings()
    diagnosis: DiagnosisSettings = DiagnosisSettings()
    remediation: RemediationSettings = RemediationSettings()
    recovery: RecoverySettings = RecoverySettings()


def default_config_dir() -> Path:
    env = os.environ.get("COORD_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "config"


def load(environ: dict[str, str] | None = None) -> CoordinatorSettings:
    return load_settings(CoordinatorSettings, default_config_dir(), ENV_PREFIX, environ)
