"""Incident record kept by the coordinator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mvrca_common.diagnosis import Belief, Question


@dataclass
class Asked:
    question: Question
    agent: str
    msg_id: str
    sent_at: float
    cost: float
    voi: float
    status: str = (
        "pending"  # pending | verifying | answered | rejected | refused | failed | timeout
    )
    value: bool | None = None
    trust: float = 1.0
    evidence_id: str | None = None
    evidence_hash: str | None = None
    summary: str | None = None
    summary_source: str | None = None
    answered_at: float | None = None
    answer_id: str | None = None
    verified: bool | None = None  # N2: True verified, False corrected, None not checked
    reported_value: bool | None = None  # value claimed by the agent when it was corrected

    def as_dict(self) -> dict[str, Any]:
        return {
            "question": self.question.id,
            "text": self.question.text,
            "agent": self.agent,
            "feature": self.question.feature,
            "status": self.status,
            "value": self.value,
            "voi_bits": round(self.voi, 3),
            "cost": round(self.cost, 3),
            "trust": self.trust,
            "evidence_id": self.evidence_id,
            "evidence_hash": self.evidence_hash,
            "summary": self.summary,
            "summary_source": self.summary_source,
            "sent_at": self.sent_at,
            "answered_at": self.answered_at,
            "verified": self.verified,
            "reported_value": self.reported_value,
        }


@dataclass
class Incident:
    incident_id: str
    opened_at: float
    alarms: list[str]
    belief: Belief
    state: str = "observing"  # observing | diagnosing | remediating | monitoring | closed
    tier1: dict[str, bool] = field(default_factory=dict)
    asked: list[Asked] = field(default_factory=list)
    diagnosis: str | None = None
    posterior: float | None = None
    diagnosed_at: float | None = None
    remediation: dict[str, Any] = field(default_factory=dict)
    closed_at: float | None = None
    resolved: bool | None = None
    report: str | None = None
    report_source: str | None = None
    timeline: list[tuple[float, str]] = field(default_factory=list)
    boosts: list[tuple[set[str], float]] = field(default_factory=list)  # N3
    norm_events: list[dict[str, Any]] = field(default_factory=list)
    sla: dict[str, Any] = field(default_factory=dict)

    def note(self, t: float, what: str) -> None:
        self.timeline.append((t, what))

    @property
    def cost(self) -> float:
        return sum(a.cost for a in self.asked)

    def summary(self) -> dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "opened_at": self.opened_at,
            "alarms": self.alarms,
            "state": self.state,
            "tier1": self.tier1,
            "diagnosis": self.diagnosis,
            "posterior": None if self.posterior is None else round(self.posterior, 4),
            "belief": {h: round(p, 4) for h, p in self.belief.p.items()},
            "diagnosed_at": self.diagnosed_at,
            "time_to_diagnosis_s": (
                None if self.diagnosed_at is None else self.diagnosed_at - self.opened_at
            ),
            "questions": [a.as_dict() for a in self.asked],
            "n_questions": len(self.asked),
            "question_cost": round(self.cost, 3),
            "remediation": {k: v for k, v in self.remediation.items() if k != "msg_id"},
            "norm_events": self.norm_events,
            "sla": self.sla,
            "closed_at": self.closed_at,
            "resolved": self.resolved,
            "mttr_s": None if self.closed_at is None else self.closed_at - self.opened_at,
            "report": self.report,
            "report_source": self.report_source,
            "timeline": [{"t": t, "event": e} for t, e in self.timeline],
        }
