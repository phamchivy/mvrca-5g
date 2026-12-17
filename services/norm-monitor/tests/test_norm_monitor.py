import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from netsim.api import create_app
from netsim.settings import load as load_netsim
from norm_monitor.monitor import NormMonitor
from norm_monitor.settings import load

from mvrca_common.agents import NetsimClient
from mvrca_common.bus import InMemoryBus
from mvrca_common.diagnosis import extract
from mvrca_common.schemas import AclMessage, Performative, Protocol, Streams

NORMS = {"norms": ["N1", "N2", "N3"]}


def run(scenario: Callable[[NormMonitor, NetsimClient, InMemoryBus], Awaitable[Any]]) -> Any:
    """``control`` acts as agent-core (domain token of core)."""

    async def go() -> Any:
        settings = load_netsim()
        settings.telemetry.enabled = False
        settings.sim.autostart = False
        settings.ue.population = 20_000
        app = create_app(settings, start_loop=False)
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):
            bus = InMemoryBus()
            control = NetsimClient(
                "http://netsim", token="dev-core", actor="agent-core", transport=transport
            )
            monitor = NormMonitor(load({}), bus, NetsimClient("http://netsim", transport=transport))
            await control.step(30)
            monitor.now = 30.0
            try:
                return await scenario(monitor, control, bus)
            finally:
                await control.close()
                await monitor.netsim.close()

    return asyncio.run(go())


async def acl(bus: InMemoryBus) -> list[AclMessage]:
    return [AclMessage.model_validate(m.data) for m in await bus.read_range(Streams.MAS_ACL)]


async def act(control: NetsimClient, action: str) -> None:
    await control.action("core", action, ["amf"])


def test_settings() -> None:
    s = load({"NORMS_SANCTIONS__N1": "50"})
    assert s.sanctions["N1"] == 50 and s.agents["core"] == "agent-core"


def test_destroyed_evidence_n1_and_n3() -> None:
    async def scenario(monitor: NormMonitor, control: NetsimClient, bus: InMemoryBus) -> None:
        await monitor.on_scenario("S3", NORMS)
        await act(control, "restart")
        await monitor.on_tick(31.0)
        types = [(e.type, e.norm) for e in monitor.ledger]
        assert types == [("violation", "N1"), ("sanction", "N1"), ("adverse-inference", "N3")]
        assert monitor.penalties == {"agent-core": 20.0}
        msgs = await acl(bus)
        assert {m.content["type"] for m in msgs} == {"sanction", "adverse-inference"}
        inference = next(m for m in msgs if m.content["type"] == "adverse-inference")
        assert inference.receiver == "coordinator" and inference.content["domain"] == "core"
        events = await bus.read_range(Streams.NORM_EVENTS)
        assert len(events) == 3
        await monitor.on_tick(40.0)  # the same record is not counted twice
        assert len(monitor.ledger) == 3

    run(scenario)


def test_snapshot_first_complies_and_commitments_are_acknowledged() -> None:
    async def scenario(monitor: NormMonitor, control: NetsimClient, bus: InMemoryBus) -> None:
        await monitor.on_scenario("S4", NORMS)
        snap = await control.snapshot("core", "amf")
        commit = AclMessage(
            protocol=Protocol.P3_COMMITMENT,
            performative=Performative.COMMIT,
            sender="agent-core",
            receiver="norm-monitor",
            content={
                "type": "commit",
                "domain": "core",
                "element": "amf",
                "snapshot_id": snap["snapshot_id"],
                "evidence": {},
            },
        )
        assert monitor.accepts(commit)
        await monitor.on_message(commit)
        await act(control, "restart")
        await monitor.on_tick(31.0)
        assert [(e.type, e.norm) for e in monitor.ledger] == [
            ("commitment", "P3"),
            ("compliance", "N1"),
        ]
        assert monitor.ledger[1].detail["committed"] is True
        (ack,) = await acl(bus)
        assert ack.receiver == "agent-core" and ack.content["type"] == "commit-ack"
        assert monitor.penalties == {}

    run(scenario)


def test_no_norms_no_sanctions() -> None:
    async def scenario(monitor: NormMonitor, control: NetsimClient, bus: InMemoryBus) -> None:
        await monitor.on_scenario("S3", {"norms": []})
        await act(control, "restart")
        await monitor.on_tick(31.0)
        assert [e.type for e in monitor.ledger] == []
        assert await acl(bus) == []

    run(scenario)


def test_n2_verifies_answers_against_the_register() -> None:
    async def scenario(monitor: NormMonitor, control: NetsimClient, bus: InMemoryBus) -> None:
        await monitor.on_scenario("S4", NORMS)
        ev = await control.probe("core", "amf", "trace", 60)
        truth = extract("amf_processing_slow", ev["item"]["data"], ev["item"]["created_at"])

        def answer(value: bool, with_evidence: bool = True) -> AclMessage:
            return AclMessage(
                protocol=Protocol.P1_DIAGNOSIS,
                performative=Performative.INFORM,
                sender="agent-core",
                receiver="coordinator",
                content={
                    "type": "answer",
                    "incident_id": "inc-001",
                    "question_id": "q_amf_processing",
                    "feature": "amf_processing_slow",
                    "value": value,
                    "evidence_id": ev["item"]["evidence_id"] if with_evidence else None,
                },
                evidence_hash=ev["hash"] if with_evidence else None,
            )

        honest, liar, hidden = answer(truth), answer(not truth), answer(not truth, False)
        for m in (honest, liar, hidden):
            await monitor.on_message(m)
        verified, v1, s1, v2, s2 = await acl(bus)
        assert verified.content["type"] == "verified"
        assert verified.content["answer_id"] == honest.msg_id
        assert verified.protocol == Protocol.NORMS and verified.receiver == "coordinator"
        assert v1.content["type"] == "violation" and v1.content["answer_id"] == liar.msg_id
        assert v1.content["verified_value"] is truth
        assert v2.content["verified_value"] is None and "without evidence" in v2.content["reason"]
        assert s1.content["type"] == s2.content["type"] == "sanction"
        assert monitor.penalties == {"agent-core": 40.0}

    run(scenario)
