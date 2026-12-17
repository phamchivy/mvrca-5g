"""Incident coordinator (operator side).

States of an incident:

1. **observing**: a network-level alarm opened it; tier-1 snapshots are
   collected for ``observe_delay_s``;
2. **diagnosing**: tier-1 features update the belief (with reduced trust),
   then questions are asked (protocol P1) one at a time by value of
   information minus cost (``voi``), all at once (``broadcast``) or not at
   all (``tier1``), until the top hypothesis passes ``stop_posterior`` with
   at least ``min_tier2_answers`` tier-2 confirmations;
3. **remediating**: in local-greedy mode the owning domain is asked to fix
   the diagnosed fault; in coordinated mode (scenario ``modes``) protocol
   P2 runs: call for proposals, ``PROPOSE`` with predicted impact, review by
   all agents (``OBJECT``), ``ACCEPT-PROPOSAL`` / ``REJECT-PROPOSAL``;
4. **monitoring**: until the service KPIs stay recovered for ``hold_s``;
5. **closed**: MTTR and the SLA penalty are recorded, the RCA report is written.

Norms (ADR-0009, from the scenario): under N2 an answer is used only once
the norm monitor verified it (or after ``verify_timeout_s``); a violation
replaces the claimed value by the verified one and lowers the agent's
trust. Under N3 destroyed evidence raises the hypotheses of its domain.
"""

from __future__ import annotations

from collections import deque
from typing import Any

from agent_coordinator.incident import Asked, Incident
from agent_coordinator.settings import CoordinatorSettings
from mvrca_common.agents import Agent, NetsimClient, NetsimError
from mvrca_common.bus import MessageBus
from mvrca_common.diagnosis import (
    Belief,
    LikelihoodModel,
    Question,
    question_cost,
    tier1_features,
)
from mvrca_common.llm import LlmClient
from mvrca_common.schemas import (
    AclMessage,
    KpiSnapshot,
    Performative,
    ProbeSpec,
    Protocol,
)
from mvrca_common.schemas.acl import BROADCAST

VERSION_MEMORY_S = 1800.0


class Coordinator(Agent):
    def __init__(
        self,
        settings: CoordinatorSettings,
        bus: MessageBus,
        netsim: NetsimClient,
        llm: LlmClient,
        model: LikelihoodModel,
        questions: dict[str, Question],
    ) -> None:
        super().__init__(settings.name, bus)
        self.settings = settings
        self.netsim = netsim
        self.llm = llm
        self.model = model
        self.questions = {qid: q for qid, q in questions.items() if q.feature in model.features}
        self.probes: dict[str, ProbeSpec] = {}
        self.catalog: dict[str, dict[str, Any]] = {}
        self.window: deque[KpiSnapshot] = deque(maxlen=1200)
        self.versions: list[tuple[float, dict[str, str]]] = []
        self.incident: Incident | None = None
        self.incidents: list[Incident] = []
        self._asked_by_msg: dict[str, Asked] = {}
        self._asked_by_answer: dict[str, Asked] = {}
        self._proposal_msgs: dict[str, AclMessage] = {}
        self._trust_override: dict[str, float] = {}
        self._inferences: list[tuple[float, set[str], str]] = []  # N3, before an incident
        self._seq = 0

    # ------------------------------------------------------------- set-up
    async def start(self) -> None:
        catalog = await self.netsim.tier2_catalog()
        self.probes = {p["kind"]: ProbeSpec.model_validate(p) for p in catalog["probes"]}
        self.catalog = {f["id"]: f for f in await self.netsim.fault_catalog()}

    async def on_scenario(self, scenario: str | None, modes: dict[str, Any]) -> None:
        await super().on_scenario(scenario, modes)
        self._trust_override.clear()
        self._inferences.clear()
        self.log.info(
            "scenario %s: norms %s, remediation %s",
            scenario,
            sorted(self.norms) or "none",
            "coordinated" if self.coordinated else "local-greedy",
        )

    def trust(self, agent: str) -> float:
        if agent in self._trust_override:
            return self._trust_override[agent]
        d = self.settings.diagnosis
        return d.trust.get(agent, d.default_trust)

    def cost(self, q: Question) -> float:
        return question_cost(q, self.probes)

    # ---------------------------------------------------------- perception
    async def on_tick(self, now: float) -> None:
        if now < self.now - 1.0:
            self._on_simulation_reset(now)
        self.now = now
        try:
            snap = await self.netsim.kpis()
            alarms = await self.netsim.alarms()
        except NetsimError:
            return
        self.window.append(snap)
        versions = {name: m.version for name, m in snap.nfs.items()}
        if not self.versions or self.versions[-1][1] != versions:
            self.versions.append((now, versions))
        rules = set(self.settings.detection.rules)
        firing = sorted({a.rule for a in alarms if a.rule in rules and a.target == "network"})
        inc = self.incident
        if inc is None:
            if firing:
                await self._open(firing)
            return
        if (
            inc.state == "observing"
            and now >= inc.opened_at + self.settings.detection.observe_delay_s
        ):
            await self._diagnose_tier1(inc)
        elif inc.state == "diagnosing":
            await self._expire_questions(inc)
            await self._decide(inc)
        elif inc.state in ("remediating", "monitoring"):
            if inc.state == "remediating":
                await self._settle_review(inc)
            await self._check_recovery(inc, bool(firing))

    def _on_simulation_reset(self, now: float) -> None:
        """The simulator was reset (new scenario): forget the old run."""
        self.log.info("simulation reset (t=%.0f -> %.0f): clearing state", self.now, now)
        if self.incident is not None:
            self.incident.state = "aborted"
            self.incident.note(self.now, "aborted: simulation reset")
        self.incident = None
        self.window.clear()
        self.versions.clear()
        self._asked_by_msg.clear()
        self._asked_by_answer.clear()
        self._proposal_msgs.clear()
        self._trust_override.clear()
        self._inferences.clear()

    def _baseline_versions(self) -> dict[str, str]:
        if not self.versions:
            return {}
        cutoff = self.now - VERSION_MEMORY_S
        base = self.versions[0][1]
        for t, v in self.versions:
            if t <= cutoff:
                base = v
        return base

    def _recent(self, seconds: float) -> list[KpiSnapshot]:
        return [s for s in self.window if s.sim_time > self.now - seconds]

    # ------------------------------------------------------------ incident
    async def _open(self, firing: list[str]) -> None:
        self._seq += 1
        inc = Incident(
            incident_id=f"inc-{self._seq:03d}",
            opened_at=self.now,
            alarms=firing,
            belief=Belief(self.model),
        )
        inc.note(self.now, f"opened on {', '.join(firing)}")
        for t, hs, domain in self._inferences:
            if self.now - t <= VERSION_MEMORY_S:
                self._adverse_inference(inc, hs, domain)
        self.incident = inc
        self.incidents.append(inc)
        await self.send(
            self.message(
                Protocol.P1_DIAGNOSIS,
                Performative.INFORM,
                BROADCAST,
                {"type": "incident-opened", "incident_id": inc.incident_id, "alarms": firing},
                text=f"Incident {inc.incident_id} opened: {', '.join(firing)}",
            )
        )

    async def _diagnose_tier1(self, inc: Incident) -> None:
        window = self._recent(self.settings.detection.window_s)
        inc.tier1 = tier1_features(window, self._baseline_versions())
        self._rebuild(inc)
        h, p = inc.belief.top()
        observed = ", ".join(f for f, v in inc.tier1.items() if v) or "none"
        inc.note(self.now, f"tier 1: {observed}; leading {h} ({p:.2f})")
        inc.state = "diagnosing"
        await self.send(
            self.message(
                Protocol.P1_DIAGNOSIS,
                Performative.INFORM,
                BROADCAST,
                {
                    "type": "belief",
                    "incident_id": inc.incident_id,
                    "stage": "tier1",
                    "tier1": inc.tier1,
                    "belief": inc.belief.p,
                },
                text=f"Tier-1 symptoms: {observed}. Leading hypothesis {h} ({p:.2f}).",
            )
        )
        await self._decide(inc)

    def _rebuild(self, inc: Incident) -> None:
        """Belief from tier 1, the usable answers and the N3 inferences."""
        d = self.settings.diagnosis
        b = Belief(self.model)
        for feature, value in inc.tier1.items():
            b.update(feature, value, d.tier1_trust)
        for a in inc.asked:
            if a.status == "answered" and a.value is not None:
                b.update(a.question.feature, a.value, a.trust)
        for hs, factor in inc.boosts:
            b.boost(hs, factor)
        inc.belief = b

    async def _expire_questions(self, inc: Incident) -> None:
        d = self.settings.diagnosis
        for a in inc.asked:
            if a.status == "pending" and self.now - a.sent_at > d.answer_timeout_s:
                a.status = "timeout"
                inc.note(self.now, f"{a.question.id} timed out")
            elif (
                a.status == "verifying"
                and self.now - (a.answered_at or a.sent_at) > d.verify_timeout_s
            ):
                inc.note(self.now, f"{a.question.id}: no verification, answer used as is")
                await self._apply(inc, a)

    def _candidates(self, inc: Incident) -> list[Question]:
        asked = {a.question.id for a in inc.asked}
        return [
            q
            for q in self.questions.values()
            if q.id not in asked and q.domain in self.settings.agents
        ]

    async def _decide(self, inc: Incident) -> None:
        if inc.state != "diagnosing" or any(
            a.status in ("pending", "verifying") for a in inc.asked
        ):
            return
        d = self.settings.diagnosis
        answered = sum(1 for a in inc.asked if a.status == "answered")
        _, p_top = inc.belief.top()
        candidates = self._candidates(inc)
        if d.strategy == "tier1":
            await self._conclude(inc)
            return
        if d.strategy == "broadcast":
            if inc.asked or not candidates:
                await self._conclude(inc)
                return
            for q in candidates:
                await self._ask(inc, q, inc.belief.voi(q.feature, self.trust(self._agent(q))))
            return
        if (p_top >= d.stop_posterior and answered >= d.min_tier2_answers) or (
            len(inc.asked) >= d.max_questions or not candidates
        ):
            await self._conclude(inc)
            return
        if p_top >= d.stop_posterior:
            # Confident from tier 1, but a fault is attributed to a vendor only
            # with tier-2 evidence: ask the suspect's domain for confirmation.
            q, disc = self._confirmation(inc, candidates)
            await self._ask(inc, q, inc.belief.voi(q.feature, self.trust(self._agent(q))))
            inc.note(self.now, f"confirmation question {q.id} (discrimination {disc:.2f})")
            return
        scored = []
        for q in candidates:
            voi = inc.belief.voi(q.feature, self.trust(self._agent(q)))
            scored.append((voi - d.lambda_cost * self.cost(q), voi, q))
        score, voi, best = max(scored, key=lambda x: (x[0], x[1]))
        if score <= 0 and answered >= d.min_tier2_answers:
            await self._conclude(inc)
            return
        await self._ask(inc, best, voi)

    def _confirmation(self, inc: Incident, candidates: list[Question]) -> tuple[Question, float]:
        """Question that best separates the leading hypothesis from the rest,
        preferring the domain that owns the leading hypothesis."""
        top, _ = inc.belief.top()
        others = {h: p for h, p in inc.belief.p.items() if h != top}
        z = sum(others.values()) or 1.0
        owner = self.catalog.get(top, {}).get("owner_domain")
        pool = [q for q in candidates if q.domain == owner] or candidates
        lam = self.settings.diagnosis.lambda_cost

        def disc(q: Question) -> float:
            f = self.model.features[q.feature]
            rest = sum(p * f[h] for h, p in others.items()) / z
            return abs(f[top] - rest)

        best = max(pool, key=lambda q: (disc(q) - lam * self.cost(q), -self.cost(q)))
        return best, disc(best)

    def _agent(self, q: Question) -> str:
        return self.settings.agents[q.domain]

    async def _ask(self, inc: Incident, q: Question, voi: float) -> None:
        agent = self._agent(q)
        msg = self.message(
            Protocol.P1_DIAGNOSIS,
            Performative.QUERY_REF,
            agent,
            {
                "type": "question",
                "incident_id": inc.incident_id,
                "question": q.model_dump(mode="json"),
                "voi_bits": round(voi, 3),
            },
            text=f"{q.text} ({q.element} {q.kind}, VOI {voi:.2f} bits)",
        )
        asked = Asked(q, agent, msg.msg_id, self.now, self.cost(q), voi, trust=self.trust(agent))
        inc.asked.append(asked)
        self._asked_by_msg[msg.msg_id] = asked
        inc.note(self.now, f"asked {agent}: {q.id}")
        await self.send(msg)

    async def _conclude(self, inc: Incident) -> None:
        h, p = inc.belief.top()
        inc.diagnosis, inc.posterior, inc.diagnosed_at = h, p, self.now
        fault = self.catalog.get(h, {})
        title = fault.get("title", h)
        inc.note(self.now, f"diagnosis {h} ({p:.2f})")
        await self.send(
            self.message(
                Protocol.P1_DIAGNOSIS,
                Performative.INFORM,
                BROADCAST,
                {
                    "type": "diagnosis",
                    "incident_id": inc.incident_id,
                    "diagnosis": h,
                    "title": title,
                    "posterior": p,
                    "belief": inc.belief.p,
                    "questions": len(inc.asked),
                    "cost": inc.cost,
                },
                text=(
                    f"Diagnosis {h} - {title} (posterior {p:.2f}) after "
                    f"{len(inc.asked)} question(s), cost {inc.cost:.2f}"
                ),
            )
        )
        owner = fault.get("owner_domain")
        agent = self.settings.agents.get(str(owner)) if owner else None
        if not self.settings.remediation.enabled or fault.get("category") != "fault" or not agent:
            inc.state = "monitoring"
            return
        if self.coordinated:
            await self._call_for_proposals(inc, agent, h, str(title), str(owner))
            return
        msg = self.message(
            Protocol.P2_REMEDIATION,
            Performative.REQUEST,
            agent,
            {
                "type": "remediate",
                "incident_id": inc.incident_id,
                "diagnosis": h,
                "title": title,
            },
            text=f"Please fix {h} ({title}) in domain {owner}",
        )
        inc.remediation = {"agent": agent, "requested_at": self.now, "msg_id": msg.msg_id}
        inc.state = "remediating"
        inc.note(self.now, f"requested fix from {agent}")
        await self.send(msg)

    async def _check_recovery(self, inc: Incident, firing: bool) -> None:
        r = self.settings.recovery
        if self.now - inc.opened_at > r.give_up_s:
            await self._close(inc, resolved=False)
            return
        recent = self._recent(r.hold_s)
        # Observed for at least hold_s: with a live stack at speed x N the
        # coordinator samples only every N simulated seconds, so count time,
        # not samples.
        observed = bool(self.window) and self.window[0].sim_time <= self.now - r.hold_s
        if firing or len(recent) < 2 or not observed:
            return
        reg = sum(s.network.registration_success_ratio for s in recent) / len(recent)
        pdu = sum(s.network.pdu_success_ratio for s in recent) / len(recent)
        start = inc.remediation.get("done_at") or inc.diagnosed_at or inc.opened_at
        if reg >= r.registration_sr and pdu >= r.pdu_sr and recent[0].sim_time > start:
            await self._close(inc, resolved=True)

    async def _close(self, inc: Incident, resolved: bool) -> None:
        inc.closed_at, inc.resolved, inc.state = self.now, resolved, "closed"
        inc.note(self.now, "service recovered" if resolved else "closed unresolved")
        self.incident = None
        mttr = inc.closed_at - inc.opened_at
        inc.sla = self._sla(inc, mttr)
        await self.send(
            self.message(
                Protocol.P1_DIAGNOSIS,
                Performative.INFORM,
                BROADCAST,
                {
                    "type": "incident-closed",
                    "incident_id": inc.incident_id,
                    "resolved": resolved,
                    "mttr_s": mttr,
                    "sla": inc.sla,
                },
                text=f"Incident {inc.incident_id} closed after {mttr:.0f} s "
                f"({'recovered' if resolved else 'unresolved'})",
            )
        )
        await self.defer(self._report(inc))

    def _sla(self, inc: Incident, mttr: float) -> dict[str, Any]:
        """The owner of a diagnosed fault pays rate x outage; an induced fault
        (e.g. F6) or no diagnosis: nobody pays."""
        fault = self.catalog.get(inc.diagnosis or "", {})
        if fault.get("category") != "fault":
            kind = fault.get("category", "no diagnosis")
            return {
                "domain": None,
                "agent": None,
                "amount": 0.0,
                "basis": f"{inc.diagnosis} ({kind}): no penalty",
            }
        owner = str(fault.get("owner_domain"))
        rate = self.settings.remediation.sla_rate_per_min
        return {
            "domain": owner,
            "agent": self.settings.agents.get(owner),
            "amount": round(rate * mttr / 60, 2),
            "basis": f"{inc.diagnosis} owned by {owner}: {rate:g}/min x {mttr / 60:.1f} min",
        }

    async def _report(self, inc: Incident) -> None:
        answers = [
            f"{a.agent} on {a.question.id}: {a.status}"
            + ("" if a.value is None else f" {a.question.feature}={a.value}")
            + (f" - {a.summary}" if a.summary else "")
            for a in inc.asked
        ]
        actions: Any = inc.remediation.get("steps", inc.remediation.get("status", "none"))
        if inc.remediation.get("rounds"):
            actions = {
                "negotiation": [
                    f"{r['option']} by {r['agent']}: {r.get('decision')}"
                    + (
                        f" (objections: {'; '.join(o['reason'] for o in r['objections'])})"
                        if r["objections"]
                        else ""
                    )
                    + (f" ({r['reason']})" if r.get("reason") else "")
                    for r in inc.remediation["rounds"]
                ],
                "steps": inc.remediation.get("steps", []),
            }
        title = self.catalog.get(inc.diagnosis or "", {}).get("title", "")
        mttr = (inc.closed_at or self.now) - inc.opened_at
        data = {
            "incident": inc.incident_id,
            "diagnosis": f"{inc.diagnosis} ({title})",
            "posterior": round(inc.posterior or 0.0, 3),
            "belief": {h: round(p, 3) for h, p in inc.belief.p.items()},
            "answers": answers,
            "actions": actions,
            "timeline": [f"t={t:.0f}s {e}" for t, e in inc.timeline],
            "norms": [
                f"{e.get('type')} {e.get('norm', '')} {e.get('agent', '')}: "
                f"{e.get('reason', '')}".strip()
                for e in inc.norm_events
            ]
            or "none",
            "sla": inc.sla.get("basis", "none"),
        }
        fallback = (
            f"Incident {inc.incident_id}: root cause {data['diagnosis']} "
            f"(posterior {data['posterior']}). Answers: {'; '.join(answers) or 'none'}. "
            f"Actions: {actions}. MTTR {mttr:.0f} s. SLA: {data['sla']}. "
            f"Norm events: {data['norms']}."
        )
        result = await self.llm.task("rca_report", data, fallback=fallback)
        inc.report, inc.report_source = result.text, result.source
        await self.send(
            self.message(
                Protocol.P1_DIAGNOSIS,
                Performative.INFORM,
                BROADCAST,
                {
                    "type": "report",
                    "incident_id": inc.incident_id,
                    "report": result.text,
                    "source": result.source,
                    "error": result.error,
                },
                text=f"RCA report for {inc.incident_id} ({result.source})",
            )
        )

    # ------------------------------------------------------------ messages
    async def on_message(self, msg: AclMessage) -> None:
        if msg.protocol == Protocol.NORMS:
            await self._on_norm(msg)
            return
        inc = self.incident
        asked = self._asked_by_msg.get(msg.in_reply_to or "")
        if asked is not None:
            if msg.content.get("type") == "answer-summary":
                asked.summary = msg.content.get("summary")
                asked.summary_source = msg.content.get("source")
                return
            await self._on_answer(msg, asked)
            return
        if (
            inc is None
            or inc.state != "remediating"
            or msg.protocol != Protocol.P2_REMEDIATION
            or msg.content.get("incident_id") != inc.incident_id
        ):
            return
        if inc.remediation.get("mode") == "coordinated":
            await self._on_p2(inc, msg)
        elif msg.in_reply_to and msg.in_reply_to == inc.remediation.get("msg_id"):
            self._on_remediation(inc, msg)

    async def _on_answer(self, msg: AclMessage, asked: Asked) -> None:
        if asked.status != "pending":
            return
        asked.answered_at = self.now
        inc = next((i for i in self.incidents if asked in i.asked), None)
        if msg.performative == Performative.INFORM and "value" in msg.content:
            asked.value = bool(msg.content["value"])
            asked.evidence_id = msg.content.get("evidence_id")
            asked.evidence_hash = msg.evidence_hash
            asked.answer_id = msg.msg_id
            self._asked_by_answer[msg.msg_id] = asked
            if "N2" in self.norms:
                asked.status = "verifying"  # wait for the norm monitor
                if inc is not None:
                    inc.note(self.now, f"{asked.agent} answered {asked.question.id}, verifying")
                return
            if inc is not None:
                await self._apply(inc, asked)
        else:
            asked.status = "refused" if msg.performative == Performative.REFUSE else "failed"
            asked.summary = msg.content.get("reason")
            if inc is not None:
                inc.note(self.now, f"{asked.agent} {asked.status} {asked.question.id}")
        if inc is not None and inc.state == "diagnosing":
            await self._decide(inc)

    async def _apply(self, inc: Incident, asked: Asked) -> None:
        """Use an answer: update the belief and tell everybody."""
        asked.status = "answered"
        if asked.value is None:
            return
        inc.belief.update(asked.question.feature, asked.value, asked.trust)
        inc.note(self.now, f"{asked.agent}: {asked.question.feature}={asked.value}")
        await self._broadcast_belief(inc, asked.question.id)

    async def _broadcast_belief(self, inc: Incident, stage: str) -> None:
        h, p = inc.belief.top()
        await self.send(
            self.message(
                Protocol.P1_DIAGNOSIS,
                Performative.INFORM,
                BROADCAST,
                {
                    "type": "belief",
                    "incident_id": inc.incident_id,
                    "stage": stage,
                    "belief": inc.belief.p,
                },
                text=f"Belief after {stage}: leading {h} ({p:.2f})",
            )
        )

    # ---------------------------------------------------------------- norms
    def _incident_of(self, asked: Asked) -> Incident | None:
        return next((i for i in self.incidents if asked in i.asked), None)

    def _domain_faults(self, domain: str) -> set[str]:
        return {
            h
            for h in self.model.hypotheses
            if self.catalog.get(h, {}).get("owner_domain") == domain
            and self.catalog.get(h, {}).get("category") == "fault"
        }

    def _adverse_inference(self, inc: Incident, hs: set[str], domain: str) -> None:
        factor = self.settings.diagnosis.adverse_inference_factor
        inc.boosts.append((hs, factor))
        inc.belief.boost(hs, factor)
        inc.note(self.now, f"N3: evidence of {domain} destroyed, {sorted(hs)} x{factor:g}")

    async def _on_norm(self, msg: AclMessage) -> None:
        c = msg.content
        kind = c.get("type")
        inc = self.incident
        if kind == "verified":
            asked = self._asked_by_answer.get(str(c.get("answer_id")))
            inc = self._incident_of(asked) if asked else None
            if asked is None or inc is None or asked.status != "verifying":
                return
            asked.verified = True
            await self._apply(inc, asked)
            if inc.state == "diagnosing":
                await self._decide(inc)
        elif kind == "violation" and c.get("norm") == "N2":
            await self._on_n2_violation(msg)
        elif kind == "adverse-inference":
            domain = str(c.get("domain"))
            hs = self._domain_faults(domain)
            if not hs:
                return
            self._inferences.append((self.now, hs, domain))
            if inc is not None:
                inc.norm_events.append(
                    {
                        "type": "adverse-inference",
                        "norm": "N3",
                        "agent": c.get("agent"),
                        "reason": f"{c.get('element')} state destroyed by {c.get('action_id')}",
                    }
                )
                self._adverse_inference(inc, hs, domain)
                if inc.state == "diagnosing":
                    await self._broadcast_belief(inc, "N3")
        elif kind == "sanction" and inc is not None:
            inc.norm_events.append(
                {
                    "type": "sanction",
                    "norm": c.get("norm"),
                    "agent": c.get("agent"),
                    "penalty": c.get("penalty"),
                    "reason": c.get("reason"),
                }
            )

    async def _on_n2_violation(self, msg: AclMessage) -> None:
        c = msg.content
        asked = self._asked_by_answer.get(str(c.get("answer_id")))
        inc = self._incident_of(asked) if asked else None
        if asked is None or inc is None:
            return
        d = self.settings.diagnosis
        self._trust_override[asked.agent] = d.violation_trust
        verified = c.get("verified_value")
        asked.reported_value = asked.value
        asked.verified = False
        if verified is None:
            asked.status, asked.value = "rejected", None
            what = "answer rejected"
        else:
            asked.status, asked.value, asked.trust = "answered", bool(verified), d.default_trust
            what = f"value replaced by the verified {asked.question.feature}={asked.value}"
        inc.norm_events.append(
            {"type": "violation", "norm": "N2", "agent": asked.agent, "reason": c.get("reason")}
        )
        inc.note(
            self.now,
            f"N2 violation by {asked.agent} on {asked.question.id}: {what}; "
            f"trust {d.violation_trust:g}",
        )
        self._rebuild(inc)
        await self._broadcast_belief(inc, f"N2 {asked.question.id}")
        if inc.state == "diagnosing":
            await self._decide(inc)

    # ------------------------------------------- P2 coordinated remediation
    async def _call_for_proposals(
        self, inc: Incident, agent: str, h: str, title: str, owner: str
    ) -> None:
        msg = self.message(
            Protocol.P2_REMEDIATION,
            Performative.REQUEST,
            agent,
            {
                "type": "call-for-proposal",
                "incident_id": inc.incident_id,
                "diagnosis": h,
                "title": title,
                "norms": sorted(self.norms),
            },
            text=f"Call for proposals: fix {h} ({title}) in domain {owner}",
        )
        inc.remediation = {
            "agent": agent,
            "mode": "coordinated",
            "requested_at": self.now,
            "msg_id": msg.msg_id,
            "rounds": [],
        }
        inc.state = "remediating"
        inc.note(self.now, f"call for proposals to {agent}")
        await self.send(msg)

    def _round(self, inc: Incident, proposal_id: Any) -> dict[str, Any] | None:
        return next(
            (r for r in inc.remediation.get("rounds", []) if r["proposal_id"] == proposal_id),
            None,
        )

    async def _on_p2(self, inc: Incident, msg: AclMessage) -> None:
        rem = inc.remediation
        c = msg.content
        if msg.performative == Performative.PROPOSE and msg.sender == rem["agent"]:
            impact = c.get("impact") or {}
            rnd: dict[str, Any] = {
                "proposal_id": c.get("proposal_id"),
                "agent": msg.sender,
                "option": c.get("option"),
                "impact": impact,
                "utility": c.get("utility"),
                "proposed_at": self.now,
                "review_until": self.now + self.settings.remediation.review_s,
                "objections": [],
                "decision": None,
            }
            rem["rounds"].append(rnd)
            self._proposal_msgs[str(rnd["proposal_id"])] = msg
            inc.note(self.now, f"proposal {rnd['option']} from {msg.sender}")
            if (
                "N1" in self.norms
                and impact.get("destroys_evidence")
                and not impact.get("snapshot_first")
            ):
                await self._decide_proposal(
                    inc, rnd, accept=False, reason="N1: destroys evidence without a snapshot"
                )
                return
            await self.send(
                self.message(
                    Protocol.P2_REMEDIATION,
                    Performative.INFORM,
                    BROADCAST,
                    {
                        "type": "proposal-review",
                        "incident_id": inc.incident_id,
                        "proposal_id": rnd["proposal_id"],
                        "owner": msg.sender,
                        "option": rnd["option"],
                        "diagnosis": c.get("diagnosis"),
                        "impact": impact,
                    },
                    text=(
                        f"Review: {msg.sender} proposes {rnd['option']} "
                        f"(induces {', '.join(impact.get('induces', [])) or 'nothing'}, "
                        f"affects {', '.join(impact.get('affects', [])) or 'nobody'})"
                    ),
                    conv_id=msg.conv_id,
                )
            )
        elif msg.performative == Performative.OBJECT:
            rnd_or_none = self._round(inc, c.get("proposal_id"))
            if rnd_or_none is not None and rnd_or_none["decision"] is None:
                rnd_or_none["objections"].append(
                    {"agent": msg.sender, "reason": str(c.get("reason"))}
                )
                inc.note(self.now, f"{msg.sender} objects to {rnd_or_none['option']}")
        elif msg.sender == rem["agent"] and msg.performative in (
            Performative.INFORM,
            Performative.FAILURE,
            Performative.REFUSE,
        ):
            self._on_remediation(inc, msg)

    async def _settle_review(self, inc: Incident) -> None:
        rounds = inc.remediation.get("rounds") or []
        if not rounds:
            return
        rnd = rounds[-1]
        if rnd["decision"] is not None or self.now < rnd["review_until"]:
            return
        if rnd["objections"] and len(rounds) < self.settings.remediation.max_rounds:
            reasons = "; ".join(f"{o['agent']}: {o['reason']}" for o in rnd["objections"])
            await self._decide_proposal(inc, rnd, accept=False, reason=reasons)
        else:
            await self._decide_proposal(inc, rnd, accept=True)

    async def _decide_proposal(
        self, inc: Incident, rnd: dict[str, Any], accept: bool, reason: str = ""
    ) -> None:
        proposal = self._proposal_msgs.get(str(rnd["proposal_id"]))
        if proposal is None:
            return
        rnd["decision"] = "accepted" if accept else "rejected"
        rnd["decided_at"] = self.now
        if reason:
            rnd["reason"] = reason
        content = {
            "type": "proposal-accepted" if accept else "proposal-rejected",
            "incident_id": inc.incident_id,
            "proposal_id": rnd["proposal_id"],
            "option": rnd["option"],
            "reason": reason,
        }
        if accept:
            inc.remediation["accepted"] = rnd["option"]
            text = f"Accept {rnd['option']} from {rnd['agent']}"
        else:
            text = f"Reject {rnd['option']} from {rnd['agent']}: {reason}"
        inc.note(self.now, text)
        await self.send(
            proposal.reply(
                Performative.ACCEPT_PROPOSAL if accept else Performative.REJECT_PROPOSAL,
                self.name,
                content,
                text=text,
            )
        )

    def _on_remediation(self, inc: Incident, msg: AclMessage) -> None:
        rem = inc.remediation
        rem["done_at"] = self.now
        rem["status"] = {
            Performative.INFORM: "done",
            Performative.REFUSE: "refused",
        }.get(msg.performative, "failed")
        rem["steps"] = msg.content.get("steps", [])
        if msg.content.get("option"):
            rem["option"] = msg.content["option"]
        if msg.content.get("reason") or msg.content.get("error"):
            rem["reason"] = msg.content.get("reason") or msg.content.get("error")
        inc.note(self.now, f"fix {rem['status']} by {msg.sender}")
        inc.state = "monitoring"
