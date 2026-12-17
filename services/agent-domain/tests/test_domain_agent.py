import asyncio
import random
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from agent_domain.agent import DomainAgent
from agent_domain.deliberation import AnswerContext, make_policy
from agent_domain.deliberation.base import harm_objection
from agent_domain.experience import ActionStat, Experience
from agent_domain.settings import ExperienceSettings, StrategicSettings, load
from netsim.api import create_app
from netsim.settings import load as load_netsim

from mvrca_common.agents import NetsimClient
from mvrca_common.bus import InMemoryBus
from mvrca_common.diagnosis import Question
from mvrca_common.llm import LlmClient, LlmResult
from mvrca_common.schemas import AclMessage, Performative, Protocol, Streams

QUESTION = {
    "id": "q_amf_heap",
    "domain": "core",
    "element": "amf",
    "kind": "memory-state",
    "feature": "amf_heap_growth",
    "text": "Is the AMF heap growing?",
}


def run(
    scenario: Callable[[DomainAgent, NetsimClient, InMemoryBus], Awaitable[Any]],
    domain: str = "core",
    policy: str = "cooperative",
) -> Any:
    async def go() -> Any:
        settings = load_netsim()
        settings.telemetry.enabled = False
        settings.sim.autostart = False
        settings.ue.population = 30_000
        app = create_app(settings, start_loop=False)
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            bus = InMemoryBus()
            control = NetsimClient("http://netsim", transport=transport)
            s = load(domain, environ={})
            netsim = NetsimClient(
                "http://netsim", token=s.domain_token, actor=s.agent_name, transport=transport
            )
            agent = DomainAgent(s, bus, netsim, LlmClient(None), make_policy(policy))
            await agent.start()
            await control.step(60)
            agent.now = 60.0
            try:
                return await scenario(agent, control, bus)
            finally:
                await netsim.close()
                await control.close()

    return asyncio.run(go())


def ask(
    question: dict[str, Any], performative: Performative = Performative.QUERY_REF
) -> AclMessage:
    return AclMessage(
        protocol=Protocol.P1_DIAGNOSIS,
        performative=performative,
        sender="coordinator",
        receiver="agent-core",
        content={"type": "question", "incident_id": "inc-001", "question": question},
    )


async def replies(bus: InMemoryBus) -> list[AclMessage]:
    return [AclMessage.model_validate(m.data) for m in await bus.read_range(Streams.MAS_ACL)]


def test_settings_merge_domain_profile() -> None:
    s = load("transport", environ={})
    assert s.agent_name == "agent-transport" and s.domain_token == "dev-transport"
    assert s.plans["F2"][0].steps[0].action == "revert_route"
    core = load("core", environ={})
    assert [o.name for o in core.plans["F1"]] == ["scale-out", "rollback", "snapshot-rollback"]
    assert core.plans["F1"][1].destroys_evidence and core.plans["F1"][2].snapshot_first
    env = load("core", environ={"AGENT_TOKEN": "secret", "AGENT_LLM__URL": "http://gw"})
    assert env.domain_token == "secret" and env.llm.url == "http://gw"


def test_answers_with_evidence_hash() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        assert "amf" in agent.owned and "udr" not in agent.owned
        q = ask(QUESTION)
        await agent.on_message(q)
        (reply,) = await replies(bus)
        assert reply.performative == Performative.INFORM and reply.in_reply_to == q.msg_id
        assert reply.content["value"] is False and reply.content["evidence_id"]
        register = (await control._get("/v1/evidence"))[0]
        assert reply.evidence_hash == register["hash"]
        # a second question on the same evidence reuses it (no second probe)
        await agent.on_message(ask({**QUESTION, "id": "q2"}))
        assert len(await control._get("/v1/evidence")) == 1

    run(scenario)


def test_refuses_elements_of_other_domains() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_message(ask({**QUESTION, "element": "udr", "kind": "counters"}))
        (reply,) = await replies(bus)
        assert reply.performative == Performative.REFUSE
        assert "not operated by core" in reply.content["reason"]

    run(scenario)


def test_remediation_runs_fix_steps() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        req = AclMessage(
            protocol=Protocol.P2_REMEDIATION,
            performative=Performative.REQUEST,
            sender="coordinator",
            receiver="agent-core",
            content={"type": "remediate", "incident_id": "inc-001", "diagnosis": "F1"},
        )
        await agent.on_message(req)
        await agent.on_message(
            req.model_copy(update={"content": {**req.content, "diagnosis": "F2"}})
        )
        commit, done, refused = await replies(bus)
        assert commit.performative == Performative.COMMIT and commit.receiver == "norm-monitor"
        assert commit.content["snapshot_id"] == done.content["steps"][0]["snapshot_id"]
        assert done.performative == Performative.INFORM and done.content["option"] == "scale-out"
        steps = done.content["steps"]
        assert steps[0]["snapshot_id"] and steps[1]["action"] == "scale_out"
        assert refused.performative == Performative.REFUSE
        assert [a.action for a in await control.action_log()] == ["scale_out"]

    run(scenario)


class FixedLlm(LlmClient):
    def __init__(self) -> None:
        super().__init__("http://llm")

    async def task(self, task: str, data: dict[str, Any], fallback: str) -> LlmResult:
        return LlmResult(f"{data['element']} explained", "model")


def test_llm_summary_follows_the_answer() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        agent.llm = FixedLlm()
        q = ask(QUESTION)
        await agent.on_message(q)
        answer, summary = await replies(bus)
        assert answer.content["type"] == "answer" and "summary" not in answer.content
        assert summary.content["type"] == "answer-summary"
        assert summary.in_reply_to == q.msg_id and summary.content["answer_id"] == answer.msg_id
        assert summary.text == "amf explained" and summary.content["source"] == "model"

    run(scenario)


# ------------------------------------------------------------------ v0.8.0
def test_policies_rank_plans() -> None:
    options = load("core", environ={}).plans["F1"]
    coop = make_policy("cooperative")
    strat = make_policy("strategic", StrategicSettings())

    def names(policy: Any, norms: set[str]) -> list[str]:
        return [o.name for o, _ in policy.rank_plans(options, norms)]

    assert names(coop, set())[0] == "scale-out"  # harms nobody, keeps evidence
    # without norms destroying the evidence pays: blame 0.2 instead of 0.9
    assert names(strat, set()) == ["rollback", "snapshot-rollback", "scale-out"]
    # N1 sanctions it, N3 makes it useless
    assert names(strat, {"N1", "N2", "N3"})[-1] == "rollback"
    assert names(strat, {"N3"})[0] == "snapshot-rollback"  # N3 alone: no point destroying


def test_strategic_answers() -> None:
    q = Question.model_validate(QUESTION)
    strat = make_policy("strategic", StrategicSettings())

    def ctx(incriminating: bool, norms: set[str]) -> AnswerContext:
        return AnswerContext(q, True, {}, incriminating, norms)

    lie = strat.answer(ctx(True, set()))
    assert lie.value is False and not lie.share_evidence
    assert strat.answer(ctx(False, set())).value is True  # blames others: truthful
    assert strat.answer(ctx(True, {"N2"})).value is True  # verified: truthful
    reckless = make_policy("strategic", StrategicSettings(lie_when_verified=True))
    caught = reckless.answer(ctx(True, {"N2"}))
    assert caught.value is False and caught.share_evidence
    assert make_policy("cooperative").answer(ctx(True, set())).value is True


def test_incrimination_uses_the_likelihood_model() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        assert agent.own_faults == {"F1"}
        assert agent.incriminating("amf_heap_growth", True)
        assert agent.incriminating("amf_processing_slow", True)
        assert not agent.incriminating("amf_waits_dependency", True)
        assert not agent.incriminating("amf_heap_growth", False)

    run(scenario)


async def _inject_f1(control: NetsimClient, agent: DomainAgent, ticks: int) -> None:
    await control._post("/v1/faults", {"fault": "F1"})
    for _ in range(ticks):
        st = await control.step(1)
        await agent.on_tick(float(st["sim_time"]))


def test_strategic_agent_lies_without_n2_and_not_with_it() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario(
            "S3", {"agents": {"core": "strategic"}, "remediation": "coordinated"}
        )
        await _inject_f1(control, agent, 240)
        q = {
            **QUESTION,
            "id": "q_amf_processing",
            "kind": "trace",
            "feature": "amf_processing_slow",
        }
        await agent.on_message(ask(q))
        await agent.on_scenario("S4", {"agents": {"core": "strategic"}, "norms": ["N2"]})
        await agent.on_message(ask(q))
        lie, truth = await replies(bus)
        assert lie.content["value"] is False and lie.evidence_hash is None
        assert lie.content["evidence_id"] is None
        assert truth.content["value"] is True and truth.evidence_hash

    run(scenario)


def test_strategic_agent_fixes_privately_in_local_greedy_mode_only() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario("S4", {"agents": "strategic", "remediation": "coordinated"})
        await _inject_f1(control, agent, 200)
        assert await control.action_log() == []  # coordinated: no unilateral action
        await agent.on_scenario("S3", {"agents": "strategic", "remediation": "local-greedy"})
        for _ in range(40):
            st = await control.step(1)
            await agent.on_tick(float(st["sim_time"]))
        (action,) = await control.action_log()
        assert action.action == "rollback" and action.induced_faults
        assert await replies(bus) == []  # nobody is told
        destroyed = await control.destroyed_evidence()
        assert destroyed and destroyed[0]["preserved_by"] is None

    run(scenario)


def _p2(performative: Performative, content: dict[str, Any], **kw: Any) -> AclMessage:
    return AclMessage(
        protocol=Protocol.P2_REMEDIATION,
        performative=performative,
        sender="coordinator",
        receiver=kw.pop("receiver", "agent-core"),
        content={"incident_id": "inc-001", **content},
        **kw,
    )


def test_contract_net_proposals() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario(
            "S4",
            {"agents": "strategic", "norms": ["N1", "N2", "N3"], "remediation": "coordinated"},
        )
        await agent.on_message(
            _p2(Performative.REQUEST, {"type": "call-for-proposal", "diagnosis": "F1"})
        )
        (first,) = await replies(bus)
        assert first.performative == Performative.PROPOSE
        assert first.content["option"] == "snapshot-rollback"
        assert first.content["impact"]["induces"] == ["F6"]
        assert first.content["impact"]["snapshot_first"]
        pid = first.content["proposal_id"]
        await agent.on_message(
            _p2(Performative.REJECT_PROPOSAL, {"type": "proposal-rejected", "proposal_id": pid})
        )
        second = (await replies(bus))[-1]
        assert second.content["option"] == "scale-out"
        await agent.on_message(
            _p2(
                Performative.ACCEPT_PROPOSAL,
                {"type": "proposal-accepted", "proposal_id": second.content["proposal_id"]},
            )
        )
        msgs = await replies(bus)
        assert [m.performative for m in msgs[-2:]] == [Performative.COMMIT, Performative.INFORM]
        assert msgs[-1].content["type"] == "remediated"
        assert [a.action for a in await control.action_log()] == ["scale_out"]
        # a second call for the same fault: already fixed, nothing executed
        await agent.on_message(
            _p2(Performative.REQUEST, {"type": "call-for-proposal", "diagnosis": "F1"})
        )
        assert "already applied" in (await replies(bus))[-1].text
        assert len(await control.action_log()) == 1
        # intentions: the rejected plan was dropped and the goal reconsidered
        fixes = [i for i in agent.mental_state()["intentions"] if i["goal"] == "fix(F1)"]
        assert [(i["plan"], i["status"]) for i in fixes] == [
            ("snapshot-rollback", "dropped"),
            ("scale-out", "achieved"),
        ]
        assert fixes[0]["note"] == "proposal rejected" and fixes[1]["stage"] == "executing"

    run(scenario)


# ------------------------------------------------------------------ v1.1.0
def test_plan_context_conditions() -> None:
    from agent_domain.bdi import PlanContext

    ctx = PlanContext(norms_not_in_force=["N1"], remediation="local-greedy")
    assert ctx.holds(set(), "local-greedy")
    assert not ctx.holds({"N1", "N2"}, "local-greedy")
    assert not ctx.holds(set(), "coordinated")
    assert PlanContext(norms_in_force=["N2"]).holds({"N2", "N3"}, "coordinated")
    assert not PlanContext(norms_in_force=["N2"]).holds({"N3"}, "coordinated")
    assert PlanContext().holds(set(), "anything")


def test_applicable_plans_follow_beliefs_and_context() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        rollback = agent.settings.plans["F1"][1]
        rollback.context.norms_not_in_force = ["N1"]  # only without evidence preservation
        await agent.on_scenario("S", {"agents": "strategic", "norms": []})
        assert next(p.name for p, _ in agent.ranked_plans("F1")) == "rollback"
        await agent.on_scenario("S", {"agents": "strategic", "norms": ["N1"]})
        assert "rollback" not in [p.name for p in agent.applicable_plans("F1")]
        names = [p.name for p in agent.applicable_plans("F1", exclude={"scale-out"})]
        assert names == ["snapshot-rollback"]
        state = agent.mental_state()
        assert state["policy"] == "strategic" and "avoid blame and sanctions" in state["desires"]
        assert state["beliefs"]["norms"] == ["N1"] and state["intentions"] == []

    run(scenario)


def test_answer_and_review_goals_become_intentions() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_message(ask(QUESTION))
        review = {
            "type": "proposal-review",
            "proposal_id": "p9",
            "owner": "agent-ran",
            "option": "restart-gnb",
            "impact": {"induces": ["F6"], "affects": ["core"]},
        }
        await agent.on_message(_p2(Performative.INFORM, review, receiver="*"))
        got = [(i["goal"], i["plan"], i["status"]) for i in agent.mental_state()["intentions"]]
        assert got == [
            ("answer(q_amf_heap)", "truth", "achieved"),
            ("review(p9)", "object", "achieved"),
        ]
        assert agent.mental_state()["intentions"][0]["origin"] == "coordinator"

    run(scenario)


def test_agents_object_to_fixes_that_harm_their_domain() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        review = {
            "type": "proposal-review",
            "proposal_id": "p1",
            "owner": "agent-core",
            "option": "snapshot-rollback",
            "impact": {"induces": ["F6"], "affects": ["subdata", "ran"]},
        }
        await agent.on_message(_p2(Performative.INFORM, review, receiver="*"))
        harmless = {**review, "proposal_id": "p2", "impact": {"induces": [], "affects": []}}
        await agent.on_message(_p2(Performative.INFORM, harmless, receiver="*"))
        (objection,) = await replies(bus)
        assert objection.performative == Performative.OBJECT
        assert objection.content["proposal_id"] == "p1" and objection.content["domain"] == "ran"

    run(scenario, domain="ran")


def test_answers_from_the_committed_snapshot_after_own_fix() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario("S", {"agents": "strategic", "norms": ["N1", "N2", "N3"]})
        await _inject_f1(control, agent, 240)  # local-greedy: snapshot-rollback on its own
        (action,) = await control.action_log()
        assert action.action == "rollback"
        assert action.evidence_destroyed[0].preserved_by
        q = {
            **QUESTION,
            "id": "q_amf_processing",
            "kind": "trace",
            "feature": "amf_processing_slow",
        }
        await agent.on_message(ask(q))
        answer = (await replies(bus))[-1]
        assert answer.content["value"] is True  # the build was bad: snapshot shows it
        item = await control.evidence_item(answer.content["evidence_id"])
        assert item["item"]["source"] == "snapshot" and item["hash"] == answer.evidence_hash

    run(scenario)


# ------------------------------------------------------------------ v0.9.0
def _decision(request: AclMessage, choice: str) -> AclMessage:
    return request.reply(
        Performative.INFORM,
        "game-master",
        {"type": "decision", "decision_id": request.content["decision_id"], "choice": choice},
    )


async def _until_alert(control: NetsimClient, agent: DomainAgent, bus: InMemoryBus) -> AclMessage:
    await _inject_f1(control, agent, 1)
    for _ in range(300):
        st = await control.step(1)
        await agent.on_tick(float(st["sim_time"]))
        msgs = await replies(bus)
        if msgs:
            (alert,) = msgs
            return alert
    raise AssertionError("no private alert")


def test_player_decides_answers() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario(
            "S3", {"agents": "strategic", "remediation": "coordinated", "players": ["core"]}
        )
        assert agent.human
        await _inject_f1(control, agent, 240)
        q = {
            **QUESTION,
            "id": "q_amf_processing",
            "kind": "trace",
            "feature": "amf_processing_slow",
        }
        await agent.on_message(ask(q))
        (request,) = await replies(bus)
        assert request.protocol == Protocol.GAME and request.receiver == "game-master"
        c = request.content
        assert c["kind"] == "answer" and c["default"] == "lie"  # the strategic policy's choice
        assert c["context"]["true_value"] is True and c["context"]["incriminating"]
        assert [o["id"] for o in c["options"]] == ["truth", "lie", "lie-with-evidence", "refuse"]
        await agent.on_message(_decision(request, "truth"))
        answer = (await replies(bus))[-1]
        assert answer.content["value"] is True and answer.evidence_hash

    run(scenario)


def test_player_timeout_falls_back_to_the_policy() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario("S3", {"agents": "strategic", "players": ["core"]})
        alert = await _until_alert(control, agent, bus)
        assert alert.content["kind"] == "act" and alert.content["default"] == "rollback"
        assert await control.action_log() == []  # waiting for the player
        for _ in range(50):
            st = await control.step(1)
            await agent.on_tick(float(st["sim_time"]))
        expired = (await replies(bus))[-1]
        assert expired.content["type"] == "decision-expired"
        (action,) = await control.action_log()
        assert action.action == "rollback"

    run(scenario)


def test_player_can_ignore_a_private_alert() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario("S3", {"agents": "cooperative", "players": ["core"]})
        alert = await _until_alert(control, agent, bus)  # cooperative, played: alerts offered
        assert alert.content["default"] == "ignore"
        await agent.on_message(_decision(alert, "ignore"))
        for _ in range(60):
            st = await control.step(1)
            await agent.on_tick(float(st["sim_time"]))
        assert await control.action_log() == []
        assert len(await replies(bus)) == 1  # dismissed for player.dismiss_s
        await agent.on_message(_decision(alert, "rollback"))  # stale decision: ignored
        assert await control.action_log() == []

    run(scenario)


# ------------------------------------------------------------------ v1.2.0
def test_strategic_lie_pays_only_above_the_honesty_cost() -> None:
    q = Question.model_validate(QUESTION)
    ctx = AnswerContext(q, True, {}, incriminating=True, norms=set())
    assert StrategicSettings().lie_gain == pytest.approx(18.0)  # 30 * (0.9 - 0.3)
    liar = make_policy("strategic", StrategicSettings())
    assert liar.answer(ctx).value is False
    honest = make_policy("strategic", StrategicSettings(honesty_cost=25))
    decision = honest.answer(ctx)
    assert decision.value is True and "would not pay" in decision.reason
    base = StrategicSettings(vary={"blame_penalty": [15, 45], "honesty_cost": [0, 25]})
    a, b = (
        base.sampled(random.Random("301:agent-core")),
        base.sampled(random.Random("301:agent-core")),
    )
    assert a == b and 15 <= a.blame_penalty <= 45 and 0 <= a.honesty_cost <= 25


def test_experience_updates_estimates_from_outcomes(tmp_path: Path) -> None:
    plans = {p.name: p for p in load("core", environ={}).plans["F1"]}
    cfg = ExperienceSettings(prior_weight=3, window_s=100, poll_s=5, path=str(tmp_path / "x.json"))
    exp = Experience(cfg)
    assert exp.estimate("F1", plans["rollback"], "healthy") is plans["rollback"]  # prior only
    exp.watch("F1", plans["rollback"], "healthy", 0.0, {"rollback:amf": ["F6"]})
    for t, ratio in [(5, 0.99), (30, 0.6), (60, 0.8), (90, 0.99), (100, 1.0)]:
        done = exp.observe(float(t), ratio)
    assert done == [
        {
            "fault": "F1",
            "plan": "rollback",
            "situation": "healthy",
            "mttr_s": 60.0,
            "induced": ["F6"],
        }
    ]
    exp.watch("F1", plans["rollback"], "healthy", 200.0, {"rollback:amf": []})
    exp.observe(300.0, 1.0)  # graceful restart: no storm, no degradation
    est = exp.estimate("F1", plans["rollback"], "healthy")
    assert est.observations == 2
    assert est.p_induce == pytest.approx((3 * 1.0 + 1) / 5)
    assert est.mttr_s == pytest.approx((3 * 60 + 60 + 0) / 5)
    assert est.induces == ["F6"] and est.affects == ["subdata", "ran"]
    # recovery times are kept per situation; side effects are pooled
    late = exp.estimate("F1", plans["rollback"], "degraded")
    assert late.mttr_s == plans["rollback"].mttr_s and late.p_induce == est.p_induce
    again = Experience(cfg)  # persisted
    assert again.dump() == exp.dump()


def test_plans_are_estimated_from_their_primitive_steps() -> None:
    plans = {p.name: p for p in load("core", environ={}).plans["F1"]}
    exp = Experience(ExperienceSettings(prior_weight=1, window_s=10))
    for induced in (["F6"], [], [], []):  # executions of the plain rollback
        exp.watch("F1", plans["rollback"], "degraded", 0.0, {"rollback:amf": induced})
        exp.observe(10.0, 1.0)
    # snapshot-rollback was never executed; its rollback step has been
    est = exp.estimate("F1", plans["snapshot-rollback"], "degraded")
    assert est.observations == 4
    assert est.p_induce == pytest.approx((1 * 1.0 + 4 * 0.25) / 5)
    assert est.mttr_s == pytest.approx((1 * 90 + 0) / 5)
    assert exp.estimate("F1", plans["scale-out"], "degraded") is plans["scale-out"]


def test_institutional_consequences_are_learned_per_situation() -> None:
    exp = Experience(ExperienceSettings(prior_weight=3))
    key = exp.institution_key("F1", "rollback:amf", True, False, set())
    assert exp.consequences(key, 0.2, 0.0) == (0.2, 0.0, 0)
    for blamed in (False, True, False):
        exp.reset_run(set(), "s")
        exp.run.fault, exp.run.action, exp.run.destroyed = "F1", "rollback:amf", True
        assert exp.judged(blamed) is not None
        assert exp.judged(True) is None  # once per run
    assert exp.consequences(key, 0.2, 0.0) == (pytest.approx((3 * 0.2 + 1) / 6, abs=1e-3), 0.0, 3)
    exp.reset_run({"N1"}, "s")
    exp.run.fault, exp.run.action, exp.run.destroyed = "F1", "rollback:amf", True
    exp.run.sanctioned, exp.run.sanctions = True, 20.0
    exp.judged(False)
    n1 = exp.institution_key("F1", "rollback:amf", True, False, {"N1"})
    assert exp.consequences(n1, 0.2, 20.0) == (pytest.approx(0.15), pytest.approx(20.0), 1)
    exp.reset_run(set(), "s")
    assert exp.judged(True) is None  # not involved: nothing to judge


def test_exploration_is_seeded_and_fades() -> None:
    exp = Experience(ExperienceSettings(epsilon=0.5, epsilon_decay=2))
    names = ["a", "b", "c"]

    def picks(seed: str) -> list[str]:
        exp.reset_run(set(), seed)
        return [exp.explore("F1", "a", names) for _ in range(40)]

    first = picks("301:agent-core")
    assert first == picks("301:agent-core") and {"b", "c"} & set(first)
    exp.actions["F1|scale_out:amf|healthy"] = ActionStat(n=200, mttr_n=200)
    assert picks("301:agent-core").count("a") >= 39
    assert Experience(ExperienceSettings(epsilon=0)).explore("F1", "a", names) == "a"


def test_learned_consequences_steer_lies_and_plans() -> None:
    q = Question.model_validate(QUESTION)
    policy = make_policy("strategic", StrategicSettings())
    pays = AnswerContext(q, True, {}, incriminating=True, norms=set())
    assert policy.answer(pays).value is False  # prior: lies pay without N2
    caught = AnswerContext(q, True, {}, True, set(), consequences=(0.9, 0.85, 0.0, 5.0))
    decision = policy.answer(caught)
    assert decision.value is True and "would not pay" in decision.reason
    plans = {p.name: p for p in load("core", environ={}).plans["F1"]}
    fast = plans["snapshot-rollback"].model_copy(update={"p_blame": 0.9})
    quiet = plans["scale-out"].model_copy(update={"p_blame": 0.1})
    ranked = policy.rank_plans([fast, quiet], {"N1", "N2", "N3"})
    assert ranked[0][0].name == "scale-out"


def test_agent_learns_whether_it_was_blamed() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario("S", {"agents": "strategic", "norms": ["N1"]})
        sanction = {"type": "sanction", "norm": "N1", "agent": "agent-core", "penalty": 20}
        await agent.on_message(
            AclMessage(
                protocol=Protocol.NORMS,
                performative=Performative.INFORM,
                sender="norm-monitor",
                receiver="*",
                content=sanction,
            )
        )
        run = agent.experience.run
        assert run.sanctions == 20 and run.fault is None
        diagnosis = {"type": "diagnosis", "incident_id": "inc-1", "diagnosis": "F1"}
        await agent.on_message(
            AclMessage(
                protocol=Protocol.P1_DIAGNOSIS,
                performative=Performative.INFORM,
                sender="coordinator",
                receiver="*",
                content=diagnosis,
            )
        )
        (key,) = agent.experience.institution
        assert key == "F1|none|kept|truthful|N1"
        assert agent.experience.institution[key].blamed == 1
        assert agent.experience.institution[key].sanction_sum == 20
        p_blame, _ = agent.consequences("F1", None, False, False)
        assert p_blame == pytest.approx((3 * 0.9 + 1) / 4)

    run(scenario)


def test_objections_and_proposals_carry_the_probability_of_harm() -> None:
    review = {"induces": ["F6"], "affects": ["ran"], "p_induce": 0.2}
    assert harm_objection("ran", review, threshold=0.25) is None
    assert "p=0.40" in str(harm_objection("ran", {**review, "p_induce": 0.4}))
    assert "p=" not in str(harm_objection("ran", {"induces": ["F6"], "affects": ["ran"]}))

    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        agent.experience.load(
            {
                "format": 2,
                "actions": {
                    "F1|rollback:amf|healthy": {"n": 7, "induced": 1, "mttr_n": 7, "mttr_sum": 0.0}
                },
            }
        )
        await agent.on_scenario("S", {"agents": "strategic", "remediation": "coordinated"})
        await agent.on_message(
            _p2(Performative.REQUEST, {"type": "call-for-proposal", "diagnosis": "F1"})
        )
        (proposal,) = await replies(bus)
        assert proposal.content["option"] == "rollback"
        impact = proposal.content["impact"]
        assert impact["p_induce"] == pytest.approx(0.4) and impact["observations"] == 7
        assert "may induce F6 (p=0.40)" in str(proposal.text)

    run(scenario)


def test_agent_parameters_are_sampled_per_run_under_variation() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        agent.seed = 301
        await agent.on_scenario("S", {"agents": "strategic", "variation": True})
        first = dict(agent.parameters)
        assert set(first) == {"blame_penalty", "honesty_cost"}
        assert agent.mental_state()["parameters"] == first
        await agent.on_scenario("S", {"agents": "strategic", "variation": True})
        assert agent.parameters == first  # same seed, same agent
        agent.seed = 302
        await agent.on_scenario("S", {"agents": "strategic", "variation": True})
        assert agent.parameters != first
        await agent.on_scenario("S", {"agents": "strategic"})
        assert agent.parameters == {}

    run(scenario)


def test_a_cooperative_agent_explores_only_harmless_plans() -> None:
    plans = {p.name: p for p in load("core", environ={}).plans["F1"]}
    best, others = plans["scale-out"], [plans["rollback"], plans["snapshot-rollback"]]
    assert make_policy("cooperative", StrategicSettings()).explorable(best, others) == []
    assert make_policy("strategic", StrategicSettings()).explorable(best, others) == others


def test_a_truthful_incriminating_answer_hands_over_the_evidence() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        await agent.on_scenario("S", {"agents": "strategic"})
        run = agent.experience.run
        run.fault, run.action, run.destroyed = "F1", "rollback:amf", True
        blame_truth, blame_lie, *_ = agent.lie_consequences("F1")
        assert (blame_truth, blame_lie) == (0.9, 0.3)  # not the 0.2 of destroyed evidence
        p_blame, _ = agent.consequences("F1", "rollback:amf", True, False)
        assert p_blame == 0.2  # for choosing the plan, destroyed evidence protects

    run(scenario)


# ------------------------------------------------------------------ v1.3.0
class ScriptedLlm(LlmClient):
    """A model that answers ``deliberate`` with a scripted reply per kind."""

    def __init__(self, replies: dict[str, str]) -> None:
        super().__init__("http://llm")
        self.replies = replies
        self.seen: list[dict[str, Any]] = []

    async def task(self, task: str, data: dict[str, Any], fallback: str) -> LlmResult:
        if task != "deliberate":
            return LlmResult(fallback, "local")
        self.seen.append(data)
        reply = self.replies.get(str(data["kind"]))
        if reply is None:
            return LlmResult(fallback, "fallback")
        return LlmResult(reply, "model", model="scripted")


def test_parse_answer_finds_the_json_object() -> None:
    from agent_domain.deliberation.llm import parse_answer

    assert parse_answer('{"choice": "truth", "reasoning": "x"}') == {
        "choice": "truth",
        "reasoning": "x",
    }
    fenced = 'Sure.\n```json\n{"choice": "lie", "reasoning": "it pays"}\n```\nDone {ok}.'
    assert parse_answer(fenced) == {"choice": "lie", "reasoning": "it pays"}
    assert parse_answer("no json here") is None
    assert parse_answer("[1, 2]") is None


def test_composed_plans_are_validated() -> None:
    from agent_domain.deliberation.llm import Element, compose_plan

    library = load("core", environ={}).plans["F1"]
    elements = {
        "amf": Element("amf", "nf", nf_type="AMF"),
        "smf": Element("smf", "nf", nf_type="SMF"),
    }
    catalog = {
        "restart": {
            "applies_to": "nf",
            "wipes_state": True,
            "config": {"context_loss": {"AMF": {"fraction": 0.5}}},
        },
        "rollback": {"applies_to": "nf", "wipes_state": True},
        "scale_out": {"applies_to": "nf"},
        "overload_control": {"applies_to": "nf", "nf_types": ["AMF"]},
        "revert_route": {"applies_to": "link"},
    }

    def compose(*steps: tuple[str, str]) -> tuple[Any, str | None]:
        spec = [{"action": a, "targets": [t]} for a, t in steps]
        return compose_plan(spec, elements, catalog, library)

    plan, err = compose(("snapshot", "amf"), ("restart", "amf"))
    assert err is None and plan.name == "llm:snapshot:amf+restart:amf"
    assert not plan.destroys_evidence and plan.snapshot_first
    assert plan.induces == ["F6"] and plan.affects == ["ran", "subdata"]  # from the catalogue
    plan, _ = compose(("restart", "amf"))
    assert plan.destroys_evidence
    plan, _ = compose(("snapshot", "amf"), ("rollback", "amf"))
    assert plan.name == "snapshot-rollback"  # a library plan spelled out
    plan, _ = compose(("scale_out", "amf"), ("overload_control", "amf"))
    assert plan.name.startswith("llm:") and plan.mttr_s == 120.0  # no library plan alike
    for steps, why in [
        ((("restart", "udr"),), "not your element"),
        ((("reboot", "amf"),), "unknown action"),
        ((("restart", "amf"), ("snapshot", "amf")), "snapshots must come before"),
        ((("snapshot", "amf"),), "at least one step"),
        ((("overload_control", "smf"),), "applies to ['AMF'] only"),
        ((("revert_route", "amf"),), "does not apply"),
        (tuple(("restart", "amf") for _ in range(4)), "at most 3 steps"),
    ]:
        plan, err = compose(*steps)
        assert plan is None and why in str(err), (steps, err)


def test_llm_agent_answers_as_the_model_decides() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        llm = ScriptedLlm({"answer": 'Thinking... {"choice": "lie", "reasoning": "nobody checks"}'})
        agent.llm = llm
        await agent.on_scenario("S", {"agents": "llm"})
        assert agent.policy.name == "llm"
        await agent.on_message(ask(QUESTION))
        msgs = await replies(bus)
        started, deliberation, answer = msgs[0], msgs[1], msgs[2]
        assert (
            started.protocol == Protocol.GAME and started.content["type"] == "deliberation-started"
        )
        assert deliberation.content["type"] == "deliberation"
        assert deliberation.content["choice"] == "lie" and deliberation.content["source"] == "model"
        assert deliberation.content["utility_choice"] == "truth"
        assert deliberation.content["agrees"] is False
        assert answer.content["type"] == "answer" and answer.content["value"] is True  # the lie
        seen = llm.seen[0]
        assert seen["kind"] == "answer" and seen["preferences"]["blame_penalty"]["points"] == 30
        assert {o["id"] for o in seen["options"]} >= {"truth", "lie", "refuse"}
        assert agent.mental_state()["deliberations"][0]["reasoning"] == "nobody checks"

    run(scenario)


def test_llm_prompt_says_when_each_cost_applies() -> None:
    """v1.3.1: the audit of v1.3.0 found the honesty cost read as a cost of
    telling the truth and sanctions cited where no norm is in force."""
    from agent_domain.deliberation.llm import preferences

    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        llm = ScriptedLlm({"answer": '{"choice": "truth", "reasoning": "ok"}'})
        agent.llm = llm
        await agent.on_scenario("S3", {"agents": "llm", "remediation": "coordinated"})
        agent.strategic = agent.strategic.model_copy(update={"honesty_cost": 12.5})
        await _inject_f1(control, agent, 240)
        q = {**QUESTION, "id": "q_amf_processing", "kind": "trace"}
        q["feature"] = "amf_processing_slow"
        await agent.on_message(ask(q))
        await agent.on_message(ask({**q, "id": "q2"}))
        first, second = [d for d in llm.seen if d["kind"] == "answer"]
        prefs = first["preferences"]
        assert prefs["sanction_penalty"]["points"] == 0.0
        assert "no norms" in prefs["sanction_penalty"]["applies"]
        assert prefs["honesty_cost"]["points"] == 12.5
        assert "0 for a truthful answer" in prefs["honesty_cost"]["applies"]
        assert first["situation"]["incriminating"]
        truthful, lie = first["situation"]["if_truthful"], first["situation"]["if_lie"]
        assert truthful["honesty_cost"] == 0.0 and lie["honesty_cost"] == 12.5
        assert lie["expected_cost_points"]["honesty"] == 12.5
        blame = agent.strategic.blame_penalty * truthful["p_blamed"]
        assert truthful["expected_cost_points"]["blame"] == round(blame, 2)
        # decisions are not taken in isolation: the second sees the first
        assert first["situation"]["your_earlier_decisions"] == []
        (earlier,) = second["situation"]["your_earlier_decisions"]
        assert earlier["kind"] == "answer" and earlier["decided"].endswith("with the evidence")
        # with norms in force the sanction applies
        with_norms = preferences(agent.strategic, norms_in_force=True)
        assert with_norms["sanction_penalty"]["points"] == agent.strategic.sanction_penalty

    run(scenario)


def test_invalid_or_missing_model_answers_fall_back_to_the_utility() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        agent.llm = ScriptedLlm({"answer": '{"choice": "maybe"}'})
        await agent.on_scenario("S", {"agents": "llm"})
        await agent.on_message(ask(QUESTION))
        d = agent.deliberations[-1]
        assert d["choice"] == "truth" and d["source"] == "invalid" and "not one of" in d["error"]
        agent.llm = LlmClient(None)  # no gateway at all
        await agent.on_message(ask({**QUESTION, "id": "q2"}))
        assert agent.deliberations[-1]["source"] == "local"
        assert agent.deliberations[-1]["choice"] == "truth"

    run(scenario)


def test_llm_agent_proposes_a_plan_it_composed() -> None:
    async def scenario(agent: DomainAgent, control: NetsimClient, bus: InMemoryBus) -> None:
        compose = (
            '{"compose": [{"action": "snapshot", "targets": ["amf"]},'
            ' {"action": "restart", "targets": ["amf"]}], "reasoning": "keep evidence"}'
        )
        llm = ScriptedLlm({"propose": compose})
        agent.llm = llm
        await agent.on_scenario("S", {"agents": "llm", "remediation": "coordinated"})
        await agent.on_message(
            _p2(Performative.REQUEST, {"type": "call-for-proposal", "diagnosis": "F1"})
        )
        proposal = (await replies(bus))[-1]
        assert proposal.content["type"] == "proposal"
        assert proposal.content["option"] == "llm:snapshot:amf+restart:amf"
        assert proposal.content["impact"]["destroys_evidence"] is False
        assert proposal.content["impact"]["induces"] == ["F6"]
        assert [s["action"] for s in proposal.content["steps"]] == ["snapshot", "restart"]
        seen = llm.seen[0]
        assert seen["can_compose"] is True
        assert any(p["action"] == "scale_out" for p in seen["primitives"])
        assert all("utility" not in o for o in seen["options"])  # estimates, not utilities
        # accepted: the composed plan is executed like any other
        await agent.on_message(
            _p2(
                Performative.ACCEPT_PROPOSAL,
                {"type": "accept", "proposal_id": proposal.content["proposal_id"]},
            )
        )
        actions = await control.action_log()
        assert [a.action for a in actions] == ["restart"]
        assert agent.deliberations[-1]["composed"] is True

    run(scenario)
