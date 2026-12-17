"""Tier-1 observations: KPIs, per-NF and per-link metrics, alarms.

Tier 1 is what the operator's central management (OSS) collects from every
vendor all the time. NF internals (queues, memory, internal timings) and
transport internals (loss, retransmissions, routing) are tier 2: only the
owning domain can obtain them, on demand (ADR-0005).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class NfMetrics(BaseModel):
    nf: str
    nf_type: str
    domain: str
    vendor: str
    replicas: int
    capacity: float = Field(description="Service units per second (all replicas)")
    offered: float = Field(description="Units offered in the last tick, per second")
    served: float
    dropped: float
    drop_ratio: float
    cpu_utilization: float
    latency_ms: float = Field(description="Response time seen by callers (incl. downstream)")
    version: str = "1.0.0"


class LinkMetrics(BaseModel):
    """Transport link as seen from its endpoints (gNB, AMF/UPF)."""

    link: str
    interface: str
    gnb: str
    messages: float = Field(description="Messages offered per second")
    throughput_mbps: float = 0.0
    ng_resets_total: int = Field(default=0, description="NG association resets (N2)")
    ng_resets_recent: int = Field(default=0, description="NG association resets, last 60 s")


class NetworkKpis(BaseModel):
    registration_attempts: float
    registration_success: float
    registration_success_ratio: float
    pdu_attempts: float
    pdu_success: float
    pdu_success_ratio: float
    ue_registered: int
    ue_registered_ratio: float = Field(description="Registered UEs / UE population")
    ue_deregistered: int
    ue_retrying: int
    ue_backoff: int
    pdu_sessions_active: int
    n3_throughput_mbps: float


class KpiSnapshot(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    sim_time: float
    tick: int
    network: NetworkKpis
    nfs: dict[str, NfMetrics]
    links: dict[str, LinkMetrics]


class AlarmSeverity(StrEnum):
    MINOR = "minor"
    MAJOR = "major"
    CRITICAL = "critical"


class Alarm(BaseModel):
    alarm_id: str
    rule: str
    severity: AlarmSeverity
    target: str = Field(description="'network', an NF name or a link name")
    text: str
    value: float
    threshold: float
    raised_at: float
    cleared_at: float | None = None

    @property
    def active(self) -> bool:
        return self.cleared_at is None
