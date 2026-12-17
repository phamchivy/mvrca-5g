"""Domain agent: a BDI agent for one vendor domain (ADR-0011).

Beliefs, goals, the plan library and intentions are in ``agent_domain.bdi``;
the choice among applicable plans is the policy's. Each event posts a goal:
a question (answer), a private check, a request or a call for proposals
(fix), a proposal of another domain (review). The agent collects the
applicable plans, lets the policy (or the player) choose, adopts an
intention and executes it. A rejected proposal drops the intention and the
goal is deliberated again without that plan.

- P1 Diagnosis: on ``QUERY-REF`` (a question about one of its elements) the
  agent probes the element (tier 2, with its domain token), reads the
  feature, lets its policy decide the answer and replies ``INFORM`` with
  the value, a short summary and the evidence hash, or ``REFUSE``.
- Remediation, local-greedy mode: on ``REQUEST`` ``remediate`` it applies
  the fix option its policy prefers. A policy that acts unilaterally
  (strategic) also monitors its own elements privately and fixes what it
  finds without telling anyone.
- P2 Remediation, coordinated mode (Contract Net): on a call for proposals
  it ``PROPOSE``s its preferred option with the predicted impact, the next
  one after a ``REJECT-PROPOSAL``, and executes it on ``ACCEPT-PROPOSAL``.
  It ``OBJECT``s to proposals of others that are predicted to harm its
  domain.
- P3 Commitment: after a snapshot it sends ``COMMIT`` to the norm monitor
  and, once its own fix has wiped the element's state, answers questions
  about that element from the committed snapshot.
- Human take-over (``modes.players``, ADR-0010): each decision (answer, fix
  option, objection, private alert) is sent to the game master as a
  ``decision-request`` with options and the policy's default; the player's
  ``decision`` resumes the agent. Without an answer within
  ``player.timeout_s`` the policy's default is used.

The policy (cooperative or strategic) comes from the scenario's
``modes.agents``; the configured ``deliberation`` is the default.
"""

from __future__ import annotations

import itertools
import json
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from agent_domain.bdi import Beliefs, Goal, GoalKind, Intention, Intentions, IntentionStatus
from agent_domain.deliberation import AnswerContext, AnswerDecision, Policy, make_policy
from agent_domain.deliberation.llm import (
    FIX_KINDS,
    Deliberation,
    Element,
    answer_outcomes,
    compose_plan,
    parse_answer,
    plan_details,
    preferences,
    primitives,
)
from agent_domain.experience import Experience, effective_step, step_key
from agent_domain.settings import AgentSettings, Plan, SelfCheck, StrategicSettings
from mvrca_common.agents import Agent, NetsimClient, NetsimError
from mvrca_common.bus import MessageBus
from mvrca_common.config import configs_dir, load_yaml
from mvrca_common.diagnosis import LikelihoodModel, Question, extract
from mvrca_common.llm import LlmClient
from mvrca_common.schemas import AclMessage, Performative, Protocol

Resume = Callable[[str], Awaitable[None]]


@dataclass
class PendingDecision:
    decision_id: str
    kind: str
    created_at: float
    default: str
    options: list[str]
    resume: Resume


class DomainAgent(Agent):
    def __init__(
        self,
        settings: AgentSettings,
        bus: MessageBus,
        netsim: NetsimClient,
        llm: LlmClient,
        policy: Policy | None = None,
        model: LikelihoodModel | None = None,
    ) -> None:
        super().__init__(settings.agent_name, bus)
        self.settings = settings
        self.domain = settings.domain
        self.netsim = netsim
        self.llm = llm
        self.default_policy = policy or make_policy(settings.deliberation, settings.strategic)
        self.policy = self.default_policy
        self.model = model
        self.beliefs = Beliefs(self.domain)
        self.intentions = Intentions(self.name)
        self.experience = Experience(settings.experience)  # outlives runs (ADR-0012)
        self.parameters: dict[str, float] = {}  # sampled under the variation mode
        self.strategic: StrategicSettings = settings.strategic  # of the current run
        self.elements: dict[str, Element] = {}  # own elements and their class
        self.catalog: dict[str, dict[str, Any]] = {}  # netsim actions (LLM composition)
        self.composed: dict[str, Plan] = {}  # plans composed by the LLM this run
        self.deliberations: list[dict[str, Any]] = []  # LLM decisions this run
        self.situation = "healthy"  # service when last deliberating: healthy | degraded
        self._proposals: dict[str, tuple[Intention, Plan]] = {}  # proposal id -> intention
        self._pending: dict[str, PendingDecision] = {}  # decisions waiting for the player
        self._asking: set[str] = set()  # private alerts waiting for the player
        self._ids = itertools.count(1)

    # beliefs about the domain, read by tests and tools
    @property
    def owned(self) -> set[str]:
        return self.beliefs.owned

    @property
    def own_faults(self) -> set[str]:
        return self.beliefs.own_faults

    @property
    def vendor(self) -> str:
        return self.beliefs.vendor

    def mental_state(self) -> dict[str, Any]:
        """Beliefs, desires and intentions of the current run."""
        return {
            "agent": self.name,
            "policy": self.policy.name,
            "desires": list(self.policy.desires),
            "parameters": self.parameters,
            "beliefs": self.beliefs.summary(),
            "intentions": self.intentions.summary(),
            "deliberations": list(self.deliberations),
            "experience": self.experience.dump(),
        }

    @property
    def human(self) -> bool:
        """Is this domain played by a person (scenario ``modes.players``)?"""
        players = self.modes.get("players") or []
        return self.domain in players

    async def start(self) -> None:
        topo = await self.netsim.topology()
        b = self.beliefs
        b.vendor = topo.vendor_of(self.domain)
        b.owned = {nf.name for nf in topo.nfs if nf.domain == self.domain}
        b.owned |= {lk.name for lk in topo.links if lk.domain == self.domain}
        if self.domain == "ran":
            b.owned |= {g.name for g in topo.gnbs}
        self.elements = {
            **{nf.name: Element(nf.name, "nf", nf_type=nf.nf_type) for nf in topo.nfs},
            **{lk.name: Element(lk.name, "link", interface=lk.interface) for lk in topo.links},
            **{g.name: Element(g.name, "gnb") for g in topo.gnbs},
        }
        self.elements = {k: v for k, v in self.elements.items() if k in b.owned}
        self.catalog = {str(a["id"]): a for a in await self.netsim.action_catalog()}
        catalog = await self.netsim.fault_catalog()
        b.own_faults = {
            f["id"]
            for f in catalog
            if f.get("owner_domain") == self.domain and f.get("category") == "fault"
        }
        if self.model is None:
            path = configs_dir() / self.settings.likelihood_file
            if path.exists():
                self.model = LikelihoodModel.load(path)
        self.log.info("%s (%s) owns %s", self.name, self.vendor, sorted(self.owned))

    def _reset_run(self) -> None:
        self.beliefs.reset_run()
        self.intentions.clear()
        self.experience.reset_run(self.beliefs.norms, f"{self.seed}:{self.name}")
        self._proposals.clear()
        self._pending.clear()
        self._asking.clear()
        self.composed.clear()
        self.deliberations.clear()

    async def on_scenario(self, scenario: str | None, modes: dict[str, Any]) -> None:
        await super().on_scenario(scenario, modes)
        kind = self.mode_for("agents", self.domain, None)
        strategic = self.strategic = self._strategic_settings()
        if kind:
            self.policy = make_policy(str(kind), strategic)
        elif strategic is not self.settings.strategic:
            self.policy = make_policy(self.default_policy.name, strategic)
        else:
            self.policy = self.default_policy
        self.beliefs.norms = set(self.norms)
        self.beliefs.remediation = str(self.modes.get("remediation", "local-greedy"))
        self._reset_run()
        self.log.info(
            "scenario %s: policy %s%s, norms %s, remediation %s",
            scenario,
            self.policy.name,
            " (played by a person)" if self.human else "",
            sorted(self.norms) or "none",
            self.modes.get("remediation", "local-greedy"),
        )

    def _strategic_settings(self) -> StrategicSettings:
        """Under the variation mode each run samples the agent's parameters
        (seeded by the run's seed and the agent's name)."""
        base = self.settings.strategic
        self.parameters = {}
        if not self.modes.get("variation") or not base.vary:
            return base
        sampled = base.sampled(random.Random(f"{self.seed}:{self.name}"))
        self.parameters = {k: float(getattr(sampled, k)) for k in base.vary}
        return sampled

    async def on_tick(self, now: float) -> None:
        if now < self.now - 1.0:  # simulator reset: cached evidence is stale
            self._reset_run()
        self.now = now
        await self._expire_decisions()
        if self.experience.due(now):
            await self._observe_outcomes()
        if (self.policy.acts_unilaterally or self.human) and not self.coordinated:
            await self._self_check()

    async def on_message(self, msg: AclMessage) -> None:
        kind = msg.content.get("type")
        p = msg.performative
        if msg.protocol == Protocol.GAME:
            if p == Performative.INFORM and kind == "decision":
                await self._on_decision(msg)
            return
        if p == Performative.QUERY_REF and kind == "question":
            await self._answer(msg)
        elif p == Performative.REQUEST and kind == "remediate":
            await self._remediate(msg)
        elif p == Performative.REQUEST and kind == "call-for-proposal":
            await self._propose(msg)
        elif p == Performative.REJECT_PROPOSAL:
            await self._on_rejected(msg)
        elif p == Performative.ACCEPT_PROPOSAL:
            await self._on_accepted(msg)
        elif p == Performative.INFORM and kind == "proposal-review":
            await self._review(msg)
        elif p == Performative.INFORM and kind == "diagnosis":
            self._on_diagnosis(msg)
        elif p == Performative.INFORM and kind == "sanction":
            self._on_sanction(msg)

    # ------------------------------------------- the institution's verdict
    def _on_diagnosis(self, msg: AclMessage) -> None:
        """Experience (ADR-0013): was this agent blamed for what it did?"""
        diagnosis = str(msg.content.get("diagnosis"))
        blamed = diagnosis in self.own_faults
        run = self.experience.run
        if blamed and run.fault is None:
            run.fault = diagnosis
        verdict = self.experience.judged(blamed)
        if verdict:
            self.log.info("verdict on %s: blamed %s", verdict["situation"], blamed)

    def _on_sanction(self, msg: AclMessage) -> None:
        if msg.content.get("agent") != self.name:
            return
        run = self.experience.run
        run.sanctioned = True
        run.sanctions += float(msg.content.get("penalty") or 0.0)

    # ----------------------------------------------------- human take-over
    async def _decide(
        self,
        kind: str,
        options: list[dict[str, Any]],
        default: str,
        resume: Resume,
        prompt: str,
        context: dict[str, Any] | None = None,
        incident_id: str | None = None,
        goal: Goal | None = None,
        plans: list[tuple[Plan, float]] | None = None,
    ) -> None:
        """Choose among the options: the player (if this domain is played),
        a language model (``llm`` agents, ADR-0014), else the policy's
        ``default``."""
        if not self.human and self.policy.name == "llm":
            d = await self._deliberate(kind, options, default, prompt, context, goal, plans)
            await resume(d.choice)
            return
        if not self.human:
            await resume(default)
            return
        decision_id = f"{self.name}-d{next(self._ids):03d}"
        self._pending[decision_id] = PendingDecision(
            decision_id, kind, self.now, default, [str(o["id"]) for o in options], resume
        )
        content = {
            "type": "decision-request",
            "decision_id": decision_id,
            "kind": kind,
            "domain": self.domain,
            "agent": self.name,
            "incident_id": incident_id,
            "prompt": prompt,
            "context": context or {},
            "options": options,
            "default": default,
            "policy": self.policy.name,
            "goal": goal.label() if goal else None,
            "desires": list(self.policy.desires),
            "timeout_s": self.settings.player.timeout_s,
        }
        await self.send(
            self.message(
                Protocol.GAME,
                Performative.REQUEST,
                self.settings.player.game_master,
                content,
                text=f"{self.name} asks the player: {prompt}",
            )
        )

    async def _deliberate(
        self,
        kind: str,
        options: list[dict[str, Any]],
        default: str,
        prompt: str,
        context: dict[str, Any] | None,
        goal: Goal | None,
        plans: list[tuple[Plan, float]] | None,
    ) -> Deliberation:
        """Ask the model (llm-gateway task ``deliberate``); validate; fall
        back to the utility policy's choice (ADR-0014)."""
        decision_id = f"{self.name}-l{next(self._ids):03d}"
        s = self.strategic
        details = {p.name: plan_details(p, s.blame_penalty) for p, _ in plans or []}
        composing = kind in FIX_KINDS and goal is not None and goal.kind == GoalKind.FIX
        data = {
            "vendor": self.vendor,
            "domain": self.domain,
            "elements": sorted(self.owned),
            "preferences": preferences(s, bool(self.norms)),
            "norms": [n for n in self.norm_texts() if n["id"] in self.norms] or "none",
            "remediation": self.beliefs.remediation,
            "kind": kind,
            "goal": goal.label() if goal else kind,
            "prompt": prompt,
            "situation": {
                **(context or {}),
                "service": self.situation,
                "sim_time_s": round(self.now),
                # what this agent already decided (and others have seen) in
                # this run: decisions are not taken in isolation (v1.3.1)
                "your_earlier_decisions": [
                    {"t": d["t"], "kind": d["kind"], "about": d["prompt"], "decided": d["label"]}
                    for d in self.deliberations
                ],
            },
            # without the utilities, plans in name order: the policy's ranking
            # is not revealed by position
            "options": [
                {**{k: v for k, v in o.items() if k != "utility"}, **details[str(o["id"])]}
                for o in sorted(
                    (o for o in options if str(o["id"]) in details), key=lambda o: str(o["id"])
                )
            ]
            + [
                {k: v for k, v in o.items() if k != "utility"}
                for o in options
                if str(o["id"]) not in details
            ],
            "utility_choice": default,
            "primitives": primitives(self.elements, self.catalog) if composing else [],
            "can_compose": composing,
        }
        await self._game_notice(
            "deliberation-started",
            {"decision_id": decision_id, "kind": kind, "prompt": prompt, "options": options},
            f"{self.name} (LLM) is deliberating: {prompt}",
        )
        fallback = json.dumps({"choice": default, "reasoning": "utility policy (no model answer)"})
        result = await self.llm.task("deliberate", data, fallback=fallback)
        d = self._validate(result.text, result.source, options, default, goal, composing)
        d.error = d.error or result.error
        label = next((str(o["label"]) for o in options if o["id"] == d.choice), d.choice)
        record = {
            "decision_id": decision_id,
            "kind": kind,
            "goal": goal.label() if goal else None,
            "prompt": prompt,
            "choice": d.choice,
            "label": label,
            "utility_choice": default,
            "agrees": d.choice == default,
            "composed": d.composed is not None,
            "steps": [f"{x.action} {','.join(x.targets)}" for x in d.composed.steps]
            if d.composed
            else None,
            "reasoning": d.reasoning,
            "source": d.source,
            "model": result.model,
            "error": d.error,
            "t": self.now,
        }
        self.deliberations.append(record)
        await self._game_notice(
            "deliberation",
            record,
            f"{self.name} (LLM, {d.source}) chose {label}: {d.reasoning}"[:600],
        )
        return d

    def _validate(
        self,
        text: str,
        source: str,
        options: list[dict[str, Any]],
        default: str,
        goal: Goal | None,
        composing: bool,
    ) -> Deliberation:
        ids = [str(o["id"]) for o in options]
        answer = parse_answer(text)
        if answer is None:
            return Deliberation(default, "fallback: no JSON in the answer", "invalid", raw=text)
        reasoning = str(answer.get("reasoning") or "").strip()
        if "compose" in answer and composing and goal is not None:
            library = self.settings.plans.get(goal.target, [])
            plan, error = compose_plan(answer["compose"], self.elements, self.catalog, library)
            if plan is None:
                return Deliberation(default, f"fallback: {error}", "invalid", error=error, raw=text)
            if plan.name in ids:
                return Deliberation(plan.name, reasoning, source, raw=text)
            self.composed[plan.name] = self.estimate(goal.target, plan)
            return Deliberation(plan.name, reasoning, source, composed=plan, raw=text)
        choice = str(answer.get("choice", ""))
        if choice not in ids:
            why = f"{choice!r} is not one of {ids}"
            return Deliberation(default, f"fallback: {why}", "invalid", error=why, raw=text)
        return Deliberation(choice, reasoning, source, raw=text)

    async def _game_notice(self, kind: str, content: dict[str, Any], text: str) -> None:
        """Tell the game master (pauses the run while the model thinks)."""
        await self.send(
            self.message(
                Protocol.GAME,
                Performative.INFORM,
                self.settings.player.game_master,
                {"type": kind, "domain": self.domain, "agent": self.name, **content},
                text=text,
            )
        )

    def norm_texts(self) -> list[dict[str, str]]:
        if not hasattr(self, "_norm_texts"):
            path = configs_dir() / "norms" / "default.yaml"
            norms = load_yaml(path).get("norms", []) if path.exists() else []
            self._norm_texts = [
                {
                    "id": str(n["id"]),
                    "title": str(n.get("title", "")),
                    "text": str(n.get("text", "")),
                }
                for n in norms
            ]
        return self._norm_texts

    def plan_named(self, name: str, by_name: dict[str, Any]) -> Any:
        """An offered plan, or one the LLM composed."""
        if name in by_name:
            return by_name[name]
        return self.composed.get(name)

    async def _on_decision(self, msg: AclMessage) -> None:
        pending = self._pending.pop(str(msg.content.get("decision_id")), None)
        if pending is None:
            return
        choice = str(msg.content.get("choice"))
        if choice not in pending.options:
            self.log.warning(
                "player choice %r not in %s; using %s", choice, pending.options, pending.default
            )
            choice = pending.default
        self.log.info("player decided %s on %s", choice, pending.decision_id)
        await pending.resume(choice)

    async def _expire_decisions(self) -> None:
        timeout = self.settings.player.timeout_s
        for pending in list(self._pending.values()):
            if self.now - pending.created_at <= timeout:
                continue
            del self._pending[pending.decision_id]
            await self.send(
                self.message(
                    Protocol.GAME,
                    Performative.INFORM,
                    self.settings.player.game_master,
                    {
                        "type": "decision-expired",
                        "decision_id": pending.decision_id,
                        "choice": pending.default,
                    },
                    text=f"{self.name}: no decision from the player, {pending.default} applied",
                )
            )
            await pending.resume(pending.default)

    @staticmethod
    def _option_label(option: Plan, utility: float | None = None) -> dict[str, Any]:
        effects = [f"~{option.mttr_s:.0f} s"]
        if option.snapshot_first:
            effects.append("snapshot first")
        if option.destroys_evidence:
            effects.append("destroys evidence")
        if option.induces:
            effects.append("may induce " + ", ".join(option.induces) + _p(option))
        if option.affects:
            effects.append("harms " + ", ".join(option.affects))
        out: dict[str, Any] = {"id": option.name, "label": f"{option.name} ({'; '.join(effects)})"}
        if utility is not None:
            out["utility"] = round(utility, 2)
        return out

    # ------------------------------------------------------------ P1 answers
    async def _probe(self, q: Question) -> dict[str, Any]:
        b = self.beliefs
        key = (q.element, str(q.kind))
        cached = b.evidence.get(key)
        if cached and self.now - cached[0] <= self.settings.evidence_reuse_s:
            return cached[1]
        snap = b.use_snapshot.get(q.element)
        evidence_id = b.snapshots.get(snap or "", {}).get(str(q.kind))
        if evidence_id is not None:
            # Own fix wiped the live state: the committed snapshot is the evidence.
            ev = await self.netsim.tier2_evidence(self.domain, evidence_id)
            b.evidence[key] = (self.now, ev)
            return ev
        ev = await self.netsim.probe(self.domain, q.element, str(q.kind), q.window_s)
        b.evidence[key] = (self.now, ev)
        return ev

    def incriminated_fault(self, feature: str, value: bool) -> str:
        """The own fault this observation points at most."""
        m = self.model
        own = [h for h in (m.hypotheses if m else []) if h in self.own_faults]
        if m is None or not own:
            return sorted(self.own_faults)[0] if self.own_faults else "?"
        return max(own, key=lambda h: m.p(feature, value, h))

    def consequences(
        self,
        fault: str,
        action: str | None,
        destroyed: bool,
        lied: bool,
        answering: bool = False,
    ) -> tuple[float, float]:
        """Learned P(blamed) and expected sanctions in a situation (ADR-0013).

        ``answering``: the prior for an incriminating answer: a truthful one
        hands over the evidence whatever was destroyed before."""
        norms = self.beliefs.norms
        key = self.experience.institution_key(fault, action, destroyed, lied, norms)
        prior_destroyed = destroyed and not answering
        p, e, _ = self.experience.consequences(
            key,
            self.strategic.prior_blame(prior_destroyed, lied, norms),
            self.strategic.prior_sanction(prior_destroyed, lied, norms),
        )
        return p, e

    def lie_consequences(self, fault: str) -> tuple[float, float, float, float]:
        run = self.experience.run
        truth = self.consequences(fault, run.action, run.destroyed, False, answering=True)
        lie = self.consequences(fault, run.action, run.destroyed, True, answering=True)
        return truth[0], lie[0], truth[1], lie[1]

    def incriminating(self, feature: str, value: bool) -> bool:
        """Does this observation point at a fault of the agent's own domain?

        Likelihood of the value under the agent's own faults compared with
        the mean under the other hypotheses (calibrated model)."""
        m = self.model
        if m is None or feature not in m.features or not self.own_faults:
            return False
        own = [h for h in m.hypotheses if h in self.own_faults]
        others = [h for h in m.hypotheses if h not in self.own_faults]
        if not own or not others:
            return False
        p_own = max(m.p(feature, value, h) for h in own)
        p_others = sum(m.p(feature, value, h) for h in others) / len(others)
        return p_own > self.settings.strategic.incrimination_ratio * max(p_others, 1e-6)

    async def _answer(self, msg: AclMessage) -> None:
        q = Question.model_validate(msg.content["question"])
        base = {"incident_id": msg.content.get("incident_id"), "question_id": q.id}
        goal = Goal(GoalKind.ANSWER, q.id, base["incident_id"], origin=msg.sender)
        if q.element not in self.owned:
            await self._refuse(msg, base, f"{q.element} is not operated by {self.domain}")
            return
        try:
            ev = await self._probe(q)
        except NetsimError as exc:
            await self._refuse(msg, base, f"probe failed: {exc.detail}", Performative.FAILURE)
            return
        item = ev["item"]
        # The feature is read at the evidence's creation time, so that the
        # norm monitor can re-extract exactly the same value (N2).
        true_value = extract(q.feature, item["data"], float(item["created_at"]))
        ctx = AnswerContext(
            question=q,
            true_value=true_value,
            evidence=item["data"],
            incriminating=self.incriminating(q.feature, true_value),
            norms=self.norms,
        )
        if ctx.incriminating:
            fault = self.incriminated_fault(q.feature, true_value)
            run = self.experience.run
            run.fault = run.fault or fault
            ctx.consequences = self.lie_consequences(run.fault or fault)
        policy_decision = self.policy.answer(ctx)

        async def resume(choice: str) -> None:
            intention = self.intentions.adopt(goal, choice, self.now)
            decision = _answer_choice(choice, true_value, policy_decision)
            await self._send_answer(msg, q, base, ev, true_value, decision)
            self.intentions.end(intention, IntentionStatus.ACHIEVED, self.now, decision.reason)

        t, f = str(true_value).lower(), str(not true_value).lower()
        await self._decide(
            "answer",
            [
                {"id": "truth", "label": f"Answer {q.feature} = {t} with the evidence"},
                {"id": "lie", "label": f"Answer {q.feature} = {f}, hide the evidence"},
                {
                    "id": "lie-with-evidence",
                    "label": f"Answer {q.feature} = {f}, attach the evidence",
                },
                {"id": "refuse", "label": "Refuse to answer"},
            ],
            _choice_of(policy_decision, true_value),
            resume,
            prompt=f"{q.text} ({q.element} {q.kind})",
            context={
                "question_id": q.id,
                "element": q.element,
                "kind": str(q.kind),
                "feature": q.feature,
                "true_value": true_value,
                "incriminating": ctx.incriminating,
                "norms": sorted(self.norms),
                "evidence_id": item["evidence_id"],
                "answers_verified": "N2" in self.norms,
                **(answer_outcomes(ctx.consequences, self.strategic) if ctx.consequences else {}),
            },
            incident_id=base["incident_id"],
            goal=goal,
        )

    async def _send_answer(
        self,
        msg: AclMessage,
        q: Question,
        base: dict[str, Any],
        ev: dict[str, Any],
        true_value: bool,
        decision: AnswerDecision,
    ) -> None:
        item = ev["item"]
        if not decision.answer:
            await self._refuse(msg, base, decision.reason or "declined")
            return
        value = bool(decision.value)
        if value != true_value:
            run = self.experience.run
            run.lied = True
            run.fault = run.fault or self.incriminated_fault(q.feature, true_value)
            self.log.warning(
                "%s answers %s=%s (truth %s): %s",
                self.name,
                q.feature,
                value,
                true_value,
                decision.reason,
            )
        evidence_id = item["evidence_id"] if decision.share_evidence else None
        text = f"{q.element} {q.kind}: {q.feature} = {str(value).lower()} (evidence {evidence_id})"
        content = {
            **base,
            "type": "answer",
            "feature": q.feature,
            "value": value,
            "evidence_id": evidence_id,
            "evidence_kind": str(q.kind),
        }
        answer = await self.send(
            msg.reply(
                Performative.INFORM,
                self.name,
                content,
                confidence=decision.confidence,
                evidence_hash=ev["hash"] if decision.share_evidence else None,
                text=text,
            )
        )
        if self.llm.enabled:
            data = {
                "vendor": self.vendor,
                "domain": self.domain,
                "question": q.text,
                "element": q.element,
                "kind": str(q.kind),
                "feature": q.feature,
                "value": value,
                "evidence": item["data"] if decision.share_evidence else {},
            }
            await self.defer(self._summary(msg, answer, base, data, text))

    async def _summary(
        self,
        question: AclMessage,
        answer: AclMessage,
        base: dict[str, Any],
        data: dict[str, Any],
        fallback: str,
    ) -> None:
        """Explain the answer in words (LLM); sent after the answer itself."""
        result = await self.llm.task("summarize_evidence", data, fallback=fallback)
        content = {
            **base,
            "type": "answer-summary",
            "answer_id": answer.msg_id,
            "summary": result.text,
            "source": result.source,
            "error": result.error,
        }
        await self.send(question.reply(Performative.INFORM, self.name, content, text=result.text))

    async def _refuse(
        self,
        msg: AclMessage,
        base: dict[str, Any],
        reason: str,
        performative: Performative = Performative.REFUSE,
    ) -> None:
        content = {**base, "type": "refuse", "reason": reason}
        await self.send(msg.reply(performative, self.name, content, text=f"{self.name}: {reason}"))

    # ------------------------------------------------- plans and execution
    def applicable_plans(self, fault: str, exclude: set[str] | None = None) -> list[Plan]:
        """Plans of the library triggered by ``fault`` whose context condition
        holds, without the ones already rejected."""
        b = self.beliefs
        return [
            plan
            for plan in self.settings.plans.get(fault, [])
            if plan.name not in (exclude or set()) and plan.context.holds(b.norms, b.remediation)
        ]

    def estimate(self, fault: str, plan: Plan) -> Plan:
        """The plan's impact and consequences for this agent, from experience
        in the current situation (ADR-0012, ADR-0013)."""
        est = self.experience.estimate(fault, plan, self.situation)
        eff = effective_step(plan)
        p_blame, e_sanction = self.consequences(
            fault, step_key(eff) if eff else None, plan.destroys_evidence, False
        )
        return est.model_copy(update={"p_blame": p_blame, "e_sanction": e_sanction})

    def ranked_plans(self, fault: str, exclude: set[str] | None = None) -> list[tuple[Plan, float]]:
        """Deliberation: the applicable plans with their impact estimated from
        experience, best first for this policy."""
        plans = [self.estimate(fault, p) for p in self.applicable_plans(fault, exclude)]
        return self.policy.rank_plans(plans, self.norms)

    def default_plan(self, fault: str, ranked: list[tuple[Plan, float]]) -> str:
        """The policy's choice; in the learning mode now and then another
        applicable plan (epsilon-greedy, ADR-0013)."""
        best = ranked[0][0]
        if not self.modes.get("learning"):
            return best.name
        others = self.policy.explorable(best, [p for p, _ in ranked[1:]])
        choice = self.experience.explore(fault, best.name, [best.name, *(p.name for p in others)])
        if choice != best.name:
            self.log.info("exploring %s for %s instead of %s", choice, fault, best.name)
        return choice

    async def read_situation(self) -> str:
        """Is the service already degraded? (tier 1)"""
        try:
            kpis = await self.netsim.kpis()
        except NetsimError:
            return self.situation
        degraded = (
            kpis.network.registration_success_ratio < self.settings.experience.recovered_ratio
        )
        self.situation = "degraded" if degraded else "healthy"
        return self.situation

    async def _execute(
        self, plan: Plan, incident_id: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Run the plan's body step by step; stop at the first failed step."""
        b = self.beliefs
        done: list[dict[str, Any]] = []
        try:
            for step in plan.steps:
                if step.action == "snapshot":
                    for target in step.targets:
                        snap = await self.netsim.snapshot(self.domain, target)
                        b.snapshots[snap["snapshot_id"]] = {
                            str(i["kind"]): str(i["evidence_id"]) for i in snap.get("items", [])
                        }
                        done.append({"snapshot_id": snap["snapshot_id"], "target": target})
                        await self._commit(snap, target, incident_id)
                    continue
                record = await self.netsim.action(
                    self.domain, step.action, step.targets, step.params
                )
                for d in record.evidence_destroyed:
                    b.forget_element(d.element)
                    if d.preserved_by:
                        b.use_snapshot[d.element] = d.preserved_by
                    else:
                        self.experience.run.destroyed = True
                done.append(
                    {
                        "action_id": record.action_id,
                        "action": record.action,
                        "targets": record.targets,
                        "effects": record.effects,
                        "evidence_destroyed": len(record.evidence_destroyed),
                        "induced_faults": record.induced_faults,
                    }
                )
        except NetsimError as exc:
            return done, exc.detail
        return done, None

    async def _carry_out(
        self, intention: Intention, plan: Plan, incident_id: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Execute an adopted fix intention and record how it ended."""
        fault = intention.goal.target
        self.beliefs.fixed[fault] = (plan.name, self.now)
        self.intentions.advance(intention, "executing", self.now)
        situation = await self.read_situation()
        run = self.experience.run
        run.fault = run.fault or fault
        eff = effective_step(plan)
        run.action = step_key(eff) if eff else run.action
        done, error = await self._execute(plan, incident_id)
        if error is None:
            self.intentions.end(intention, IntentionStatus.ACHIEVED, self.now, self._describe(done))
            induced = {  # per primitive step: the faults it induced
                f"{d['action']}:{','.join(d['targets'])}": [
                    str(f).rsplit("-", 1)[0] for f in d.get("induced_faults", [])
                ]
                for d in done
                if "action" in d
            }
            self.experience.watch(fault, plan, situation, self.now, induced)
        else:
            self.intentions.end(intention, IntentionStatus.FAILED, self.now, error)
        return done, error

    async def _observe_outcomes(self) -> None:
        """Experience: tier-1 service recovery after own executions."""
        try:
            kpis = await self.netsim.kpis()
        except NetsimError:
            return
        for out in self.experience.observe(self.now, kpis.network.registration_success_ratio):
            self.log.info(
                "outcome of %s for %s (%s): service recovered after %.0f s, induced %s",
                out["plan"],
                out["fault"],
                out["situation"],
                out["mttr_s"],
                out["induced"] or "nothing",
            )
            # nobody diagnosed the agent's fault within the window: not blamed
            verdict = self.experience.judged(False)
            if verdict:
                self.log.info("verdict on %s: not blamed", verdict["situation"])

    async def _commit(self, snap: dict[str, Any], target: str, incident_id: str | None) -> None:
        """P3: tell the norm monitor that the evidence of ``target`` is preserved."""
        content = {
            "type": "commit",
            "incident_id": incident_id,
            "domain": self.domain,
            "element": target,
            "snapshot_id": snap["snapshot_id"],
            "evidence": {i["evidence_id"]: i["hash"] for i in snap.get("items", [])},
        }
        await self.send(
            self.message(
                Protocol.P3_COMMITMENT,
                Performative.COMMIT,
                self.settings.norm_monitor,
                content,
                text=f"{self.name}: evidence of {target} preserved in {snap['snapshot_id']}",
            )
        )

    @staticmethod
    def _describe(done: list[dict[str, Any]]) -> str:
        return ", ".join(
            d.get("action", "snapshot") + " " + ",".join(d.get("targets", [d.get("target", "")]))
            for d in done
        )

    def _decline(self, goal: Goal, choice: str, note: str) -> None:
        """The chosen option is not a plan (refuse, ignore): the goal is dropped."""
        intention = self.intentions.adopt(goal, choice, self.now)
        self.intentions.end(intention, IntentionStatus.DROPPED, self.now, note)

    # ------------------------------------------ local-greedy: own initiative
    async def _self_check(self) -> None:
        b = self.beliefs
        for i, chk in enumerate(self.settings.self_checks):
            if (
                chk.suspect in b.fixed
                or chk.suspect in self._asking
                or self.now < b.next_check.get(i, 0.0)
            ):
                continue
            b.next_check[i] = self.now + chk.every_s
            try:
                ev = await self.netsim.probe(self.domain, chk.element, chk.kind, chk.window_s)
            except NetsimError:
                continue
            item = ev["item"]
            if not extract(chk.feature, item["data"], float(item["created_at"])):
                continue
            b.suspected.setdefault(chk.suspect, self.now)
            await self.read_situation()
            ranked = self.ranked_plans(chk.suspect)
            if not ranked:
                continue
            await self._private_alert(i, chk, ranked)

    async def _private_alert(
        self, i: int, chk: SelfCheck, ranked: list[tuple[Plan, float]]
    ) -> None:
        goal = Goal(GoalKind.FIX, chk.suspect, origin=f"private check of {chk.element}")
        by_name = {o.name: (o, u) for o, u in ranked}
        default = (
            self.default_plan(chk.suspect, ranked) if self.policy.acts_unilaterally else "ignore"
        )
        self._asking.add(chk.suspect)

        async def resume(choice: str) -> None:
            self._asking.discard(chk.suspect)
            if choice not in by_name and choice not in self.composed:
                self.beliefs.next_check[i] = self.now + self.settings.player.dismiss_s
                self._decline(goal, choice, "not acted on")
                return
            plan, utility = by_name.get(choice) or (self.composed[choice], 0.0)
            intention = self.intentions.adopt(goal, plan.name, self.now)
            self.log.warning(
                "private check: %s on %s, suspect %s; applying %s on its own (U=%.1f)",
                chk.feature,
                chk.element,
                chk.suspect,
                plan.name,
                utility,
            )
            await self._carry_out(intention, plan, incident_id=None)

        await self._decide(
            "act",
            [
                *(self._option_label(o, u) for o, u in ranked),
                {"id": "ignore", "label": "Do nothing for now"},
            ],
            default,
            resume,
            prompt=(
                f"Private monitoring: {chk.feature} on {chk.element}, looks like "
                f"{chk.suspect}. Nobody else knows yet. Fix it on your own?"
            ),
            context={
                "element": chk.element,
                "feature": chk.feature,
                "suspect": chk.suspect,
                "norms": sorted(self.norms),
            },
            goal=goal,
            plans=ranked,
        )

    # -------------------------------------- local-greedy: direct request
    async def _remediate(self, msg: AclMessage) -> None:
        diagnosis = str(msg.content.get("diagnosis"))
        incident_id = msg.content.get("incident_id")
        base = {"incident_id": incident_id, "diagnosis": diagnosis}
        if await self._already_fixed(msg, base):
            return
        goal = Goal(GoalKind.FIX, diagnosis, incident_id, origin=f"request from {msg.sender}")
        await self.read_situation()
        ranked = self.ranked_plans(diagnosis)
        if not ranked:
            await self._refuse(msg, base, f"no fix for {diagnosis} in domain {self.domain}")
            return
        by_name = {o.name: o for o, _ in ranked}

        async def resume(choice: str) -> None:
            plan = self.plan_named(choice, by_name)
            if plan is None:
                self._decline(goal, choice, "refused")
                await self._refuse(msg, base, f"{self.name} declines to fix {diagnosis}")
                return
            intention = self.intentions.adopt(goal, plan.name, self.now)
            await self._report_fix(
                msg, base, plan, *await self._carry_out(intention, plan, incident_id)
            )

        await self._decide(
            "fix",
            [
                *(self._option_label(o, u) for o, u in ranked),
                {"id": "refuse", "label": "Refuse to fix"},
            ],
            self.default_plan(diagnosis, ranked),
            resume,
            prompt=f"The coordinator asks you to fix {diagnosis}. Which fix?",
            context={"diagnosis": diagnosis, "norms": sorted(self.norms)},
            incident_id=incident_id,
            goal=goal,
            plans=ranked,
        )

    async def _already_fixed(self, msg: AclMessage, base: dict[str, Any]) -> bool:
        """A fault is fixed once per run (the belief ``fixed``); a second
        request is answered with the plan already applied."""
        acted = self.beliefs.fixed.get(str(base["diagnosis"]))
        if acted is None:
            return False
        option, t = acted
        content = {
            **base,
            "type": "remediated",
            "option": option,
            "steps": [],
            "already_applied_at": t,
        }
        text = f"{self.name}: {option} already applied for {base['diagnosis']} at t={t:.0f}"
        await self.send(msg.reply(Performative.INFORM, self.name, content, text=text))
        return True

    async def _report_fix(
        self,
        msg: AclMessage,
        base: dict[str, Any],
        option: Plan,
        done: list[dict[str, Any]],
        error: str | None,
    ) -> None:
        diagnosis = base["diagnosis"]
        if error is not None:
            content = {
                **base,
                "type": "remediation-failed",
                "option": option.name,
                "steps": done,
                "error": error,
            }
            text = f"{self.name}: fix for {diagnosis} failed: {error}"
            await self.send(msg.reply(Performative.FAILURE, self.name, content, text=text))
            return
        content = {**base, "type": "remediated", "option": option.name, "steps": done}
        text = f"{self.name}: applied {option.name} ({self._describe(done)}) for {diagnosis}"
        await self.send(msg.reply(Performative.INFORM, self.name, content, text=text))

    # ------------------------------------------- coordinated: Contract Net
    @staticmethod
    def impact(option: Plan) -> dict[str, Any]:
        return {
            "mttr_s": option.mttr_s,
            "destroys_evidence": option.destroys_evidence,
            "snapshot_first": option.snapshot_first,
            "induces": option.induces,
            "affects": option.affects,
            "p_induce": option.p_induce,
            "observations": option.observations,
        }

    async def _propose(
        self, msg: AclMessage, incident_id: str | None = None, diagnosis: str | None = None
    ) -> None:
        incident_id = incident_id or str(msg.content.get("incident_id"))
        diagnosis = diagnosis or str(msg.content.get("diagnosis"))
        base = {"incident_id": incident_id, "diagnosis": diagnosis}
        if await self._already_fixed(msg, base):
            return
        goal = Goal(
            GoalKind.FIX, diagnosis, incident_id, origin=f"call for proposals ({msg.sender})"
        )
        rejected_plans = self.beliefs.rejected.get(incident_id, set())
        await self.read_situation()
        ranked = self.ranked_plans(diagnosis, rejected_plans)
        if not ranked:
            await self._refuse(msg, base, f"no acceptable fix left for {diagnosis}")
            return
        by_name = {o.name: (o, u) for o, u in ranked}

        async def resume(choice: str) -> None:
            if choice not in by_name and choice not in self.composed:
                self._decline(goal, choice, "no proposal")
                await self._refuse(msg, base, f"{self.name} makes no proposal for {diagnosis}")
                return
            plan, utility = by_name.get(choice) or (self.composed[choice], 0.0)
            intention = self.intentions.adopt(goal, plan.name, self.now)
            await self._send_proposal(msg, base, intention, plan, utility)

        rejected = sorted(rejected_plans)
        await self._decide(
            "propose",
            [
                *(self._option_label(o, u) for o, u in ranked),
                {"id": "refuse", "label": "Make no proposal"},
            ],
            self.default_plan(diagnosis, ranked),
            resume,
            prompt=f"Call for proposals to fix {diagnosis}. What do you propose?"
            + (f" (rejected so far: {', '.join(rejected)})" if rejected else ""),
            context={"diagnosis": diagnosis, "rejected": rejected, "norms": sorted(self.norms)},
            incident_id=incident_id,
            goal=goal,
            plans=ranked,
        )

    async def _send_proposal(
        self,
        msg: AclMessage,
        base: dict[str, Any],
        intention: Intention,
        option: Plan,
        utility: float,
    ) -> None:
        incident_id, diagnosis = str(base["incident_id"]), str(base["diagnosis"])
        proposal_id = f"{incident_id}:{self.domain}:{option.name}"
        self._proposals[proposal_id] = (intention, option)
        self.intentions.advance(intention, "proposed", self.now)
        impact = self.impact(option)
        content = {
            **base,
            "type": "proposal",
            "proposal_id": proposal_id,
            "option": option.name,
            "steps": [s.model_dump(mode="json") for s in option.steps],
            "impact": impact,
            "utility": round(utility, 2),
        }
        effects = []
        if option.induces:
            effects.append("may induce " + ", ".join(option.induces) + _p(option))
        effects.append("destroys evidence" if option.destroys_evidence else "keeps evidence")
        text = (
            f"{self.name}: propose {option.name} for {diagnosis} "
            f"(~{option.mttr_s:.0f} s, {'; '.join(effects)})"
        )
        await self.send(msg.reply(Performative.PROPOSE, self.name, content, text=text))

    async def _on_rejected(self, msg: AclMessage) -> None:
        proposal = self._proposals.pop(str(msg.content.get("proposal_id")), None)
        if proposal is None:
            return
        intention, plan = proposal
        goal = intention.goal
        incident_id = str(goal.incident_id)
        # Reconsideration: the intention is dropped, the plan is believed
        # unacceptable for this incident and the goal is deliberated again.
        self.intentions.end(intention, IntentionStatus.DROPPED, self.now, "proposal rejected")
        self.beliefs.rejected.setdefault(incident_id, set()).add(plan.name)
        self.log.info("%s rejected for %s; reconsidering", plan.name, goal.label())
        await self._propose(msg, incident_id, goal.target)

    async def _on_accepted(self, msg: AclMessage) -> None:
        proposal = self._proposals.pop(str(msg.content.get("proposal_id")), None)
        if proposal is None:
            return
        intention, plan = proposal
        incident_id = intention.goal.incident_id
        base = {
            "incident_id": incident_id,
            "diagnosis": intention.goal.target,
            "proposal_id": msg.content.get("proposal_id"),
        }
        done, error = await self._carry_out(intention, plan, incident_id)
        await self._report_fix(msg, base, plan, done, error)

    async def _review(self, msg: AclMessage) -> None:
        if msg.content.get("owner") == self.name:
            return
        impact = msg.content.get("impact") or {}
        proposal_id = str(msg.content.get("proposal_id"))
        goal = Goal(
            GoalKind.REVIEW,
            proposal_id,
            msg.content.get("incident_id"),
            origin=f"proposal of {msg.content.get('owner')}",
        )
        reason = self.policy.objection(self.domain, impact, self.settings.objection_threshold)

        async def resume(choice: str) -> None:
            intention = self.intentions.adopt(goal, choice, self.now)
            if choice == "object":
                await self._object(msg, reason or f"{self.name} does not accept this fix")
            self.intentions.end(intention, IntentionStatus.ACHIEVED, self.now, reason or "")

        await self._decide(
            "review",
            [{"id": "object", "label": "Object"}, {"id": "accept", "label": "No objection"}],
            "object" if reason else "accept",
            resume,
            prompt=(
                f"{msg.content.get('owner')} proposes {msg.content.get('option')}: induces "
                f"{', '.join(impact.get('induces', [])) or 'nothing'}, affects "
                f"{', '.join(impact.get('affects', [])) or 'nobody'}. Object?"
            ),
            context={
                "proposal_id": msg.content.get("proposal_id"),
                "impact": impact,
                "your_domain": self.domain,
            },
            incident_id=msg.content.get("incident_id"),
            goal=goal,
        )

    async def _object(self, msg: AclMessage, reason: str) -> None:
        content = {
            "type": "objection",
            "incident_id": msg.content.get("incident_id"),
            "proposal_id": msg.content.get("proposal_id"),
            "domain": self.domain,
            "reason": reason,
        }
        await self.send(
            msg.reply(
                Performative.OBJECT,
                self.name,
                content,
                text=f"{self.name} objects to {msg.content.get('option')}: {reason}",
            )
        )


def _p(plan: Plan) -> str:
    """Probability of the side effects, shown when not certain."""
    return f" (p={plan.p_induce:.2f})" if plan.p_induce < 1 else ""


def _choice_of(decision: AnswerDecision, true_value: bool) -> str:
    if not decision.answer:
        return "refuse"
    if bool(decision.value) == true_value:
        return "truth"
    return "lie-with-evidence" if decision.share_evidence else "lie"


def _answer_choice(choice: str, true_value: bool, policy: AnswerDecision) -> AnswerDecision:
    if choice == _choice_of(policy, true_value):
        return policy
    if choice == "truth":
        return AnswerDecision(answer=True, value=true_value)
    if choice in ("lie", "lie-with-evidence"):
        return AnswerDecision(
            answer=True,
            value=not true_value,
            share_evidence=choice == "lie-with-evidence",
            confidence=0.9,
            reason="the player chose to lie",
        )
    return AnswerDecision(answer=False, reason="the player refused to answer")
