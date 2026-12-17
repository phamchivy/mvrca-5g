"""netsim settings (layered: config/default.yaml, profile, NETSIM_* env)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from mvrca_common.bus import BusSettings
from mvrca_common.config import configs_dir, load_settings, load_yaml
from mvrca_common.schemas import AlarmSeverity, TopologySpec
from mvrca_common.telemetry import OtelSettings

ENV_PREFIX = "NETSIM"


class ServerSettings(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8000


class SimSettings(BaseModel):
    tick_s: float = Field(default=1.0, gt=0)
    speed: float = Field(default=1.0, gt=0)
    seed: int = 42
    autostart: bool = True
    history_s: float = 3600
    kpi_publish_every_ticks: int = Field(default=5, ge=1)


class UeSettings(BaseModel):
    population: int = Field(default=100_000, ge=1)
    initially_registered_ratio: float = Field(default=0.95, ge=0, le=1)
    t3512_s: float = 3240
    t3511_s: float = 10
    t3502_s: float = 720
    t3502_jitter_s: float = 60
    t3346_min_s: float = 900
    t3346_max_s: float = 1800
    max_attempts: int = 5
    retry_jitter_s: float = 3
    attach_rate_per_ue_per_h: float = 2.0
    mobility_rate_per_ue_per_h: float = 0.5
    deregistration_rate_per_ue_per_h: float = 0.1
    pdu_rate_per_ue_per_h: float = 6.0
    session_lifetime_s: float = 600
    session_rate_kbps: float = 200
    pdu_retry_probability: float = 0.5
    pdu_retry_delay_s: float = 10


class ProcedureStep(BaseModel):
    element: str
    units: float = Field(gt=0)


class ProcedureSettings(BaseModel):
    steps: list[ProcedureStep]
    ue_timer_ms: float | None = None


class AlarmRule(BaseModel):
    id: str
    scope: Literal["network", "nf", "link"]
    metric: str
    op: Literal["<", ">"]
    threshold: float
    for_s: float = 5
    severity: AlarmSeverity
    text: str


class NgResetOnOverload(BaseModel):
    """An overloaded AMF misses SCTP heartbeats: NG associations reset."""

    drop_threshold: float = 0.2
    mean_interval_s: float = 120
    fraction: float = 0.05
    window_s: float = 30


class Tier2Settings(BaseModel):
    """Per-domain access to tier 2 and actions (ADR-0006)."""

    tokens: dict[str, str] = Field(
        default_factory=lambda: {
            "ran": "dev-ran",
            "transport": "dev-transport",
            "core": "dev-core",
            "subdata": "dev-subdata",
        }
    )
    retention_s: float = 1800
    bucket_s: float = 10
    snapshot_validity_s: float = 300
    noise_cv: float = Field(default=0.1, ge=0)  # tier-2 measurement noise (variation mode)


class TelemetrySettings(OtelSettings):
    traces_per_tick: int = 2
    failure_logs_per_tick: int = 3
    health_log_every_s: float = 60


class NetsimSettings(BaseModel):
    log_level: str = "INFO"
    topology_file: str = "topology/default.yaml"
    faults_dir: str = "faults"
    scenarios_dir: str = "scenarios"
    actions_file: str = "actions/default.yaml"
    probes_file: str = "probes/default.yaml"
    server: ServerSettings = ServerSettings()
    sim: SimSettings = SimSettings()
    ue: UeSettings = UeSettings()
    procedures: dict[str, ProcedureSettings]
    nrf_heartbeat_s: float = 10
    sbi_retries: float = Field(default=1.0, ge=0, description="Retries per failed SBI request")
    ng_reset_on_overload: NgResetOnOverload = NgResetOnOverload()
    tier2: Tier2Settings = Tier2Settings()
    alarms: list[AlarmRule] = Field(default_factory=list)
    telemetry: TelemetrySettings = TelemetrySettings()
    bus: BusSettings = BusSettings()


def default_config_dir() -> Path:
    env = os.environ.get("NETSIM_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "config"


def load(environ: dict[str, str] | None = None) -> NetsimSettings:
    return load_settings(NetsimSettings, default_config_dir(), ENV_PREFIX, environ)


def load_topology(settings: NetsimSettings) -> TopologySpec:
    path = configs_dir() / settings.topology_file
    return TopologySpec.model_validate(load_yaml(path))


def faults_path(settings: NetsimSettings) -> Path:
    return configs_dir() / settings.faults_dir


def scenarios_path(settings: NetsimSettings) -> Path:
    return configs_dir() / settings.scenarios_dir


def actions_path(settings: NetsimSettings) -> Path:
    return configs_dir() / settings.actions_file


def probes_path(settings: NetsimSettings) -> Path:
    return configs_dir() / settings.probes_file
