"""Events published by the simulator and the institution layer."""

from __future__ import annotations

import time
import uuid
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class EventType(StrEnum):
    KPI_SNAPSHOT = "kpi-snapshot"
    ALARM_RAISED = "alarm-raised"
    ALARM_CLEARED = "alarm-cleared"
    FAULT_INJECTED = "fault-injected"  # sim.truth
    FAULT_CLEARED = "fault-cleared"  # sim.truth
    SCENARIO_STARTED = "scenario-started"  # sim.truth
    PROBE_EXECUTED = "probe-executed"
    SNAPSHOT_TAKEN = "snapshot-taken"
    ACTION_EXECUTED = "action-executed"
    EVIDENCE_DESTROYED = "evidence-destroyed"
    CONTROL = "control"


class SimEvent(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    type: EventType
    source: str
    sim_time: float
    wall_time: float = Field(default_factory=time.time)
    payload: dict[str, Any] = Field(default_factory=dict)
