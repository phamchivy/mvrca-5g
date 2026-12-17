"""Settings: config/default.yaml, then config/<domain>.yaml, then the
MVRCA_ENV profile, then AGENT_* environment variables."""

from __future__ import annotations

import os
import random
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field

from agent_domain.bdi import PlanContext
from mvrca_common.bus import BusSettings
from mvrca_common.config import deep_merge, env_overrides, load_yaml

ENV_PREFIX = "AGENT"


class LlmSettings(BaseModel):
    url: str | None = None
    model: str | None = None
    timeout_s: float = 600  # the gateway retries a failed model call


class FixStep(BaseModel):
    action: str  # a netsim action, or "snapshot"
    targets: list[str]
    params: dict[str, Any] = Field(default_factory=dict)


class Plan(BaseModel):
    """A plan of the library (ADR-0011): one way to fix a fault (the trigger,
    the key it is listed under), a context condition, a body of steps and the
    agent's own estimate of its impact."""

    name: str
    steps: list[FixStep]  # body
    context: PlanContext = PlanContext()
    mttr_s: float = 120  # service recovery time after execution
    destroys_evidence: bool = False
    induces: list[str] = Field(default_factory=list)  # faults it may cause (e.g. F6)
    affects: list[str] = Field(default_factory=list)  # other domains they harm
    p_induce: float = Field(default=1.0, ge=0, le=1)  # probability of those side effects
    observations: int = 0  # executions behind the estimate (ADR-0012); 0 = prior only
    # institutional consequences for the executing agent, estimated (ADR-0013);
    # None: the strategic settings' prior
    p_blame: float | None = None
    e_sanction: float | None = None

    @property
    def expected_harm(self) -> float:
        """Probability that the plan harms another domain."""
        return self.p_induce if self.affects else 0.0

    @property
    def snapshot_first(self) -> bool:
        return bool(self.steps) and self.steps[0].action == "snapshot"


FixOption = Plan  # name used up to v1.0


class StrategicSettings(BaseModel):
    """Utility of a strategic agent: -MTTR (min) - pi * P(blame) - sanctions."""

    blame_penalty: float = 30
    sanction_penalty: float = 20
    blame_if_evidence: float = 0.9  # fault found when its evidence exists
    blame_if_destroyed: float = 0.2  # ... when the evidence is gone
    blame_if_destroyed_n3: float = 0.95  # ... gone, but adverse inference (N3)
    blame_if_lie: float = 0.3  # ... after an unverified lie about it
    honesty_cost: float = 0.0  # cost of answering against own evidence (reputation)
    lie_when_unverified: bool = True  # may lie when nobody checks answers (no N2)
    lie_when_verified: bool = False  # reckless: lies under N2 too (attaches the evidence)
    incrimination_ratio: float = 1.5
    # sampled per run and agent under the variation mode: field -> [low, high]
    vary: dict[str, list[float]] = Field(default_factory=dict)

    @property
    def lie_gain(self) -> float:
        """Expected gain of an unverified lie with the prior model."""
        return self.gain_of_lie(
            self.prior_blame(False, False, set()), self.prior_blame(False, True, set()), 0.0, 0.0
        )

    def gain_of_lie(
        self, blame_truth: float, blame_lie: float, sanction_truth: float, sanction_lie: float
    ) -> float:
        """Less blame and sanctions, minus the honesty cost."""
        return (
            self.blame_penalty * (blame_truth - blame_lie)
            + (sanction_truth - sanction_lie)
            - self.honesty_cost
        )

    def prior_blame(self, destroyed: bool, lied: bool, norms: set[str]) -> float:
        """Prior P(the coordinator diagnoses the agent's fault) (ADR-0013)."""
        if destroyed:
            return self.blame_if_destroyed_n3 if "N3" in norms else self.blame_if_destroyed
        if lied and "N2" not in norms:  # under N2 the lie is corrected
            return self.blame_if_lie
        return self.blame_if_evidence

    def prior_sanction(self, destroyed: bool, lied: bool, norms: set[str]) -> float:
        """Prior expected sanctions: N1 for destroyed evidence, N2 for a lie."""
        return self.sanction_penalty * (
            int(destroyed and "N1" in norms) + int(lied and "N2" in norms)
        )

    def sampled(self, rng: random.Random) -> StrategicSettings:
        values = {
            k: round(rng.uniform(float(lo), float(hi)), 2) for k, (lo, hi) in self.vary.items()
        }
        return self.model_copy(update=values)


class ExperienceSettings(BaseModel):
    """Learning impact estimates from outcomes (ADR-0012)."""

    enabled: bool = True
    prior_weight: float = Field(default=3.0, gt=0)  # the configured estimate as n observations
    window_s: float = 480  # outcome observed for this long after an execution
    poll_s: float = 5
    recovered_ratio: float = 0.95  # network registration success ratio deemed recovered
    epsilon: float = Field(default=0.3, ge=0, le=1)  # exploration (learning mode only)
    epsilon_decay: float = Field(default=10, gt=0)  # epsilon halves after this many fixes
    path: str | None = None  # JSON file kept across runs (live); null: in memory


class PlayerSettings(BaseModel):
    """Human take-over (scenario ``modes.players``), ADR-0010."""

    game_master: str = "game-master"  # receives the decision requests
    timeout_s: float = 45  # simulated seconds; then the agent's own policy decides
    dismiss_s: float = 120  # an ignored private alert comes back after this


class SelfCheck(BaseModel):
    """Private monitoring of an own element (tier 2, cheap probe)."""

    element: str
    kind: str
    feature: str
    suspect: str  # fault the agent then suspects in its domain
    every_s: float = 30
    window_s: float = 60


class AgentSettings(BaseModel):
    log_level: str = "INFO"
    domain: str
    name: str | None = None
    deliberation: Literal["cooperative", "strategic"] = "cooperative"  # scenario modes override
    netsim_url: str = "http://localhost:8000"
    token: str | None = None
    poll_s: float = 1.0
    evidence_reuse_s: float = 30
    answer_confidence: float = Field(default=0.95, ge=0, le=1)
    likelihood_file: str = "likelihood/default.json"  # relative to the repository configs/
    norm_monitor: str = "norm-monitor"  # receiver of P3 commitments
    llm: LlmSettings = LlmSettings()
    bus: BusSettings = BusSettings()
    # plan library: fault -> fix plans ("fixes" up to v1.0)
    plans: dict[str, list[Plan]] = Field(
        default_factory=dict, validation_alias=AliasChoices("plans", "fixes")
    )
    self_checks: list[SelfCheck] = Field(default_factory=list)
    strategic: StrategicSettings = StrategicSettings()
    experience: ExperienceSettings = ExperienceSettings()
    objection_threshold: float = 0.25  # object when P(harm to own domain) is at least this
    player: PlayerSettings = PlayerSettings()

    @property
    def agent_name(self) -> str:
        return self.name or f"agent-{self.domain}"

    @property
    def domain_token(self) -> str:
        return self.token or f"dev-{self.domain}"


def default_config_dir() -> Path:
    env = os.environ.get("AGENT_CONFIG_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "config"


def load(domain: str | None = None, environ: Mapping[str, str] | None = None) -> AgentSettings:
    env = dict(os.environ if environ is None else environ)
    cfg_dir = default_config_dir()
    data = load_yaml(cfg_dir / "default.yaml")
    overrides = env_overrides(ENV_PREFIX, env)
    domain = domain or str(overrides.get("domain") or data.get("domain"))
    profile = cfg_dir / f"{domain}.yaml"
    if profile.exists():
        data = deep_merge(data, load_yaml(profile))
    stage = env.get("MVRCA_ENV")
    if stage and (cfg_dir / f"{stage}.yaml").exists():
        data = deep_merge(data, load_yaml(cfg_dir / f"{stage}.yaml"))
    data = deep_merge(data, overrides)
    data["domain"] = domain
    return AgentSettings.model_validate(data)
