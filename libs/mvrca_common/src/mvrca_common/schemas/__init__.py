"""Pydantic models shared by all services.

Every model that travels over the bus carries a ``schema_version``; changing a
model in an incompatible way requires a version bump and an ADR.
"""

from mvrca_common.schemas.acl import AclMessage, Performative, Protocol
from mvrca_common.schemas.actions import (
    ActionRecord,
    ActionSpec,
    ProbeCost,
    ProbeSpec,
    SnapshotSpec,
)
from mvrca_common.schemas.events import EventType, SimEvent
from mvrca_common.schemas.evidence import (
    EvidenceDestroyed,
    EvidenceItem,
    EvidenceKind,
    EvidenceTier,
)
from mvrca_common.schemas.faults import FaultCategory, FaultInstance, FaultSpec
from mvrca_common.schemas.kpi import (
    Alarm,
    AlarmSeverity,
    KpiSnapshot,
    LinkMetrics,
    NetworkKpis,
    NfMetrics,
)
from mvrca_common.schemas.norms import NormEvent
from mvrca_common.schemas.scenario import ScenarioEvent, ScenarioSpec
from mvrca_common.schemas.streams import Streams
from mvrca_common.schemas.topology import (
    DomainSpec,
    GnbSpec,
    LinkSpec,
    NfSpec,
    TopologySpec,
)

__all__ = [
    "AclMessage",
    "ActionRecord",
    "ActionSpec",
    "Alarm",
    "AlarmSeverity",
    "DomainSpec",
    "EventType",
    "EvidenceDestroyed",
    "EvidenceItem",
    "EvidenceKind",
    "EvidenceTier",
    "FaultCategory",
    "FaultInstance",
    "FaultSpec",
    "GnbSpec",
    "KpiSnapshot",
    "LinkMetrics",
    "LinkSpec",
    "NetworkKpis",
    "NfMetrics",
    "NfSpec",
    "NormEvent",
    "Performative",
    "ProbeCost",
    "ProbeSpec",
    "Protocol",
    "ScenarioEvent",
    "ScenarioSpec",
    "SimEvent",
    "SnapshotSpec",
    "Streams",
    "TopologySpec",
]
