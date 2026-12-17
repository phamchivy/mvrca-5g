"""Episode view: the dashboard's state, built from recorded bus events.

``EpisodeView.apply`` folds one recording event (live or replayed) into the
view; everything the dashboard shows is derived from it. Pure Python, no UI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_MESSAGES = 2000


@dataclass
class Question:
    question_id: str
    agent: str
    text: str
    element: str
    kind: str
    feature: str
    asked_at: float
    voi_bits: float = 0.0
    status: str = "pending"  # pending | answered | refused | rejected | corrected
    value: bool | None = None
    evidence_id: str | None = None
    has_hash: bool = False
    verified: bool | None = None
    verified_value: bool | None = None
    summary: str = ""
    msg_id: str = ""
    answer_id: str = ""

    def row(self) -> dict[str, Any]:
        value = "-" if self.value is None else str(self.value).lower()
        if self.verified_value is not None and self.verified_value != self.value:
            value = f"{value} -> {str(self.verified_value).lower()}"
        check = {True: "verified", False: "violation", None: ""}[self.verified]
        return {
            "id": self.question_id,
            "t": round(self.asked_at),
            "agent": self.agent.replace("agent-", ""),
            "question": self.text,
            "value": value,
            "evidence": self.evidence_id or ("hidden" if self.status == "answered" else "-"),
            "status": self.status,
            "check": check,
            "voi": round(self.voi_bits, 2),
        }


@dataclass
class Round:
    proposal_id: str
    agent: str
    option: str
    impact: dict[str, Any]
    proposed_at: float
    objections: list[dict[str, str]] = field(default_factory=list)
    decision: str | None = None
    reason: str = ""


@dataclass
class Incident:
    incident_id: str
    opened_at: float
    alarms: list[str]
    beliefs: list[tuple[str, float, dict[str, float]]] = field(default_factory=list)
    tier1: dict[str, bool] = field(default_factory=dict)
    questions: dict[str, Question] = field(default_factory=dict)
    diagnosis: str | None = None
    title: str = ""
    posterior: float | None = None
    diagnosed_at: float | None = None
    remediation: str = ""  # local-greedy request or coordinated
    rounds: list[Round] = field(default_factory=list)
    fix: str = ""
    fixed_at: float | None = None
    closed_at: float | None = None
    resolved: bool | None = None
    mttr_s: float | None = None
    sla: dict[str, Any] = field(default_factory=dict)
    report: str = ""
    report_source: str = ""

    @property
    def state(self) -> str:
        if self.closed_at is not None:
            return "closed" if self.resolved else "closed (unresolved)"
        if self.fixed_at is not None:
            return "monitoring"
        if self.diagnosis is not None:
            return "remediating"
        return "diagnosing"

    def round(self, proposal_id: Any) -> Round | None:
        return next((r for r in self.rounds if r.proposal_id == proposal_id), None)


@dataclass
class EpisodeView:
    header: dict[str, Any] = field(default_factory=dict)
    t: float = 0.0
    t0: float | None = None  # scenario start
    sim: dict[str, Any] = field(default_factory=dict)  # running, speed (live only)
    kpi: list[dict[str, float]] = field(default_factory=list)
    nfs: dict[str, dict[str, Any]] = field(default_factory=dict)
    links: dict[str, dict[str, Any]] = field(default_factory=dict)
    alarms: dict[str, dict[str, Any]] = field(default_factory=dict)
    faults: dict[str, dict[str, Any]] = field(default_factory=dict)
    actions: list[dict[str, Any]] = field(default_factory=list)
    destroyed: list[dict[str, Any]] = field(default_factory=list)
    snapshots: int = 0
    probes: int = 0
    messages: list[dict[str, Any]] = field(default_factory=list)
    incidents: dict[str, Incident] = field(default_factory=dict)
    norm_events: list[dict[str, Any]] = field(default_factory=list)
    decisions: dict[str, dict[str, Any]] = field(default_factory=dict)  # pending
    decided: list[dict[str, Any]] = field(default_factory=list)
    thinking: dict[str, dict[str, Any]] = field(default_factory=dict)  # LLM deliberating
    requested_actions: set[str] = field(default_factory=set)
    failed_registrations: float = 0.0
    events: int = 0
    _last_tick: int | None = None

    # ------------------------------------------------------------ queries
    @property
    def modes(self) -> dict[str, Any]:
        modes: dict[str, Any] = self.header.get("modes") or {}
        return modes

    @property
    def incident(self) -> Incident | None:
        return next(reversed(self.incidents.values()), None) if self.incidents else None

    @property
    def players(self) -> list[str]:
        return list(self.modes.get("players") or [])

    def outcome(self) -> dict[str, Any]:
        inc = self.incident
        sanctions = sum(
            float(e.get("detail", {}).get("penalty", 0))
            for e in self.norm_events
            if e.get("type") == "sanction"
        )
        sla = inc.sla if inc else {}
        return {
            "failed_registrations": round(self.failed_registrations),
            "induced_faults": sum(1 for f in self.faults.values() if f["category"] == "induced"),
            "evidence_lost": sum(1 for d in self.destroyed if not d.get("preserved_by")),
            "evidence_destroyed": len(self.destroyed),
            "own_actions": sum(
                1 for a in self.actions if a["action_id"] not in self.requested_actions
            ),
            "violations": sum(1 for e in self.norm_events if e.get("type") == "violation"),
            "sanctions": sanctions,
            "diagnosis": inc.diagnosis if inc else None,
            "mttr_s": inc.mttr_s if inc else None,
            "sla_payer": sla.get("domain"),
            "sla_penalty": sla.get("amount", 0.0),
        }

    def truth(self) -> list[str]:
        return [f["fault_id"] for f in self.faults.values() if f["category"] == "fault"]

    def active_alarm_targets(self) -> set[str]:
        return {str(a["target"]) for a in self.alarms.values()}

    # -------------------------------------------------------------- apply
    def apply(self, event: dict[str, Any]) -> None:
        self.events += 1
        self.t = max(self.t, float(event.get("t", self.t)))
        stream, data = event["stream"], event["data"]
        if stream == "mas.acl":
            self._acl(data)
        elif stream == "norm.events":
            self.norm_events.append(data)
        elif stream in ("sim.events", "sim.truth"):
            self._sim(str(data.get("type")), data.get("payload") or {}, float(data["sim_time"]))

    def _sim(self, kind: str, p: dict[str, Any], t: float) -> None:
        if kind == "kpi-snapshot":
            n = p["network"]
            tick = int(p.get("tick", 0))
            step = 5 if self._last_tick is None else max(tick - self._last_tick, 1)
            self._last_tick = tick
            self.failed_registrations += (
                max(n["registration_attempts"] - n["registration_success"], 0.0) * step
            )
            self.kpi.append(
                {
                    "t": t,
                    "reg_sr": n["registration_success_ratio"],
                    "pdu_sr": n["pdu_success_ratio"],
                    "registered": n["ue_registered"],
                    "attempts": n["registration_attempts"],
                }
            )
            self.nfs.update(p.get("nfs") or {})
            self.links.update(p.get("links") or {})
        elif kind == "alarm-raised":
            self.alarms[p["alarm_id"]] = p
        elif kind == "alarm-cleared":
            self.alarms.pop(p["alarm_id"], None)
        elif kind in ("fault-injected", "fault-cleared"):
            self.faults[p["instance_id"]] = p
        elif kind == "scenario-started":
            self.t0 = t
        elif kind == "action-executed":
            self.actions.append(p)
        elif kind == "evidence-destroyed":
            self.destroyed.append(p)
        elif kind == "snapshot-taken":
            self.snapshots += 1
        elif kind == "probe-executed":
            self.probes += 1
        elif kind == "control":
            action = p.get("action")
            if action in ("pause", "resume"):
                self.sim["running"] = action == "resume"
            elif action == "speed":
                self.sim["speed"] = p.get("factor")
            elif action == "scenario-started":
                self.t0 = t

    # ----------------------------------------------------------------- ACL
    def _acl(self, m: dict[str, Any]) -> None:
        c: dict[str, Any] = m.get("content") or {}
        kind = str(c.get("type", ""))
        t = float(m.get("sim_time", self.t))
        perf = str(m.get("performative"))
        if kind != "belief" or c.get("stage") == "tier1":
            self.messages.append(
                {
                    "t": t,
                    "sender": m.get("sender"),
                    "receiver": m.get("receiver"),
                    "performative": perf,
                    "protocol": m.get("protocol"),
                    "type": kind,
                    "text": m.get("text") or kind,
                }
            )
            if len(self.messages) > MAX_MESSAGES:
                del self.messages[: len(self.messages) - MAX_MESSAGES]
        if m.get("protocol") == "game":
            self._game(kind, c, t)
            return
        inc_id = c.get("incident_id")
        if kind == "incident-opened":
            self.incidents[str(inc_id)] = Incident(str(inc_id), t, list(c.get("alarms", [])))
            return
        inc = self.incidents.get(str(inc_id)) if inc_id else self.incident
        if kind == "remediated":
            for s in c.get("steps", []):
                if "action_id" in s:
                    self.requested_actions.add(str(s["action_id"]))
        if inc is None:
            return
        handler = _HANDLERS.get(kind)
        if handler is not None:
            handler(self, inc, m, c, t)

    def _game(self, kind: str, c: dict[str, Any], t: float) -> None:
        if kind == "decision-request":
            self.decisions[str(c["decision_id"])] = {**c, "requested_at": t}
        elif kind == "deliberation-started":  # an LLM agent thinks (ADR-0014)
            self.thinking[str(c.get("decision_id"))] = {**c, "requested_at": t}
        elif kind == "deliberation":
            started = self.thinking.pop(str(c.get("decision_id")), {})
            self.decided.append({**started, **c, "by": "llm", "t": t})
        elif kind in ("decision", "decision-expired"):
            req = self.decisions.pop(str(c.get("decision_id")), None)
            if req is not None:
                by = c.get("by", "player") if kind == "decision" else "timeout"
                self.decided.append({**req, "choice": c.get("choice"), "by": by, "t": t})


# --------------------------------------------------------------- handlers
def _question(
    v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float
) -> None:
    q = c.get("question") or {}
    qid = str(q.get("id"))
    inc.questions[qid] = Question(
        question_id=qid,
        agent=str(m.get("receiver")),
        text=str(q.get("text", qid)),
        element=str(q.get("element", "")),
        kind=str(q.get("kind", "")),
        feature=str(q.get("feature", "")),
        asked_at=t,
        voi_bits=float(c.get("voi_bits", 0.0)),
        msg_id=str(m.get("msg_id", "")),
    )


def _answer(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    q = inc.questions.get(str(c.get("question_id")))
    if q is None:
        return
    q.status = "answered"
    q.value = bool(c.get("value"))
    q.evidence_id = c.get("evidence_id")
    q.has_hash = bool(m.get("evidence_hash"))
    q.answer_id = str(m.get("msg_id", ""))


def _refused(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    q = inc.questions.get(str(c.get("question_id")))
    if q is not None:
        q.status = "refused"


def _summary(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    q = inc.questions.get(str(c.get("question_id")))
    if q is not None:
        q.summary = str(c.get("summary", ""))


def _verified(
    v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float
) -> None:
    q = inc.questions.get(str(c.get("question_id")))
    if q is not None:
        q.verified = True


def _violation(
    v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float
) -> None:
    q = inc.questions.get(str(c.get("question_id")))
    if q is None or m.get("protocol") != "norms":
        return
    q.verified = False
    q.verified_value = c.get("verified_value")
    q.status = "corrected" if q.verified_value is not None else "rejected"


def _belief(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    belief = {str(k): float(x) for k, x in (c.get("belief") or {}).items()}
    inc.beliefs.append((str(c.get("stage")), t, belief))
    if c.get("stage") == "tier1":
        inc.tier1 = dict(c.get("tier1") or {})


def _diagnosis(
    v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float
) -> None:
    inc.diagnosis = str(c.get("diagnosis"))
    inc.title = str(c.get("title", ""))
    inc.posterior = float(c.get("posterior", 0.0))
    inc.diagnosed_at = t
    belief = {str(k): float(x) for k, x in (c.get("belief") or {}).items()}
    if belief:
        inc.beliefs.append(("diagnosis", t, belief))


def _remediate(
    v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float
) -> None:
    inc.remediation = f"request to {m.get('receiver')}"


def _cfp(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    inc.remediation = f"call for proposals to {m.get('receiver')}"


def _proposal(
    v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float
) -> None:
    inc.rounds.append(
        Round(
            proposal_id=str(c.get("proposal_id")),
            agent=str(m.get("sender")),
            option=str(c.get("option")),
            impact=dict(c.get("impact") or {}),
            proposed_at=t,
        )
    )


def _objection(
    v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float
) -> None:
    rnd = inc.round(c.get("proposal_id"))
    if rnd is not None:
        rnd.objections.append({"agent": str(m.get("sender")), "reason": str(c.get("reason", ""))})


def _decided(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    rnd = inc.round(c.get("proposal_id"))
    if rnd is not None:
        rnd.decision = "accepted" if c.get("type") == "proposal-accepted" else "rejected"
        rnd.reason = str(c.get("reason", ""))


def _fixed(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    if c.get("type") == "remediated":
        inc.fix = str(c.get("option", "")) or "applied"
        if c.get("already_applied_at") is not None:
            inc.fix += f" (already applied at t={float(c['already_applied_at']):.0f})"
    else:
        inc.fix = f"failed: {c.get('error', '')}"
    inc.fixed_at = t


def _closed(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    inc.closed_at = t
    inc.resolved = bool(c.get("resolved"))
    inc.mttr_s = c.get("mttr_s")
    inc.sla = dict(c.get("sla") or {})


def _report(v: EpisodeView, inc: Incident, m: dict[str, Any], c: dict[str, Any], t: float) -> None:
    inc.report = str(c.get("report", ""))
    inc.report_source = str(c.get("source", ""))


_HANDLERS = {
    "question": _question,
    "answer": _answer,
    "refuse": _refused,
    "answer-summary": _summary,
    "verified": _verified,
    "violation": _violation,
    "belief": _belief,
    "diagnosis": _diagnosis,
    "remediate": _remediate,
    "call-for-proposal": _cfp,
    "proposal": _proposal,
    "objection": _objection,
    "proposal-accepted": _decided,
    "proposal-rejected": _decided,
    "remediated": _fixed,
    "remediation-failed": _fixed,
    "incident-closed": _closed,
    "report": _report,
}


def build_view(header: dict[str, Any], events: list[dict[str, Any]]) -> EpisodeView:
    view = EpisodeView(header=header)
    for e in events:
        view.apply(e)
    return view


def session_controls(header: dict[str, Any], presets: dict[str, Any]) -> dict[str, Any]:
    """The control values of a running session (agents and regime presets,
    seed, variation), so that a reloaded page shows what is running."""
    modes = header.get("modes") or {}
    agents = next(
        (
            name
            for name, spec in (presets.get("agents") or {}).items()
            if spec == modes.get("agents")
        ),
        "",
    )
    regime = next(
        (
            name
            for name, spec in (presets.get("regimes") or {}).items()
            if sorted(spec.get("norms") or []) == sorted(modes.get("norms") or [])
            and spec.get("remediation") == modes.get("remediation")
        ),
        "",
    )
    return {
        "agents": agents,
        "regime": regime,
        "seed": header.get("seed"),
        "variation": bool(modes.get("variation")),
    }
