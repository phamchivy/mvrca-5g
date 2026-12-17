import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx
from game_master.api import create_app
from game_master.desk import DecisionError, PlayerDesk
from game_master.settings import load
from netsim.api import create_app as create_netsim
from netsim.settings import load as load_netsim

from mvrca_common.agents import NetsimClient
from mvrca_common.bus import InMemoryBus
from mvrca_common.schemas import AclMessage, Performative, Protocol, Streams

Scenario = Callable[[httpx.AsyncClient, NetsimClient, InMemoryBus], Awaitable[Any]]


def run(scenario: Scenario, tmp_path: Path, pause_on_decision: bool = True) -> Any:
    async def go() -> Any:
        bus = InMemoryBus()
        ns = load_netsim()
        ns.telemetry.enabled = False
        ns.sim.autostart = False
        ns.ue.population = 20_000
        netsim_app = create_netsim(ns, start_loop=False, bus=bus)
        netsim = NetsimClient("http://netsim", transport=httpx.ASGITransport(app=netsim_app))
        settings = load({})
        settings.recordings_dir = str(tmp_path)
        settings.poll_s = 0.02
        settings.order_window_s = 0.02
        settings.pause_on_decision = pause_on_decision
        app = create_app(settings, bus=bus, netsim=netsim)
        async with (
            netsim_app.router.lifespan_context(netsim_app),
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gm") as gm,
        ):
            await asyncio.sleep(0.05)  # desk and recorder subscribe
            try:
                return await scenario(gm, netsim, bus)
            finally:
                await netsim.close()

    return asyncio.run(go())


def test_settings() -> None:
    s = load({"GM_PAUSE_ON_DECISION": "false", "GM_SERVER__PORT": "9200"})
    assert not s.pause_on_decision and s.server.port == 9200


def test_catalog(tmp_path: Path) -> None:
    async def scenario(gm: httpx.AsyncClient, netsim: NetsimClient, bus: InMemoryBus) -> None:
        cat = (await gm.get("/v1/catalog")).json()
        assert {"S1", "S2a", "S3", "S4"} <= {s["id"] for s in cat["scenarios"]}
        assert cat["agents"] == ["cooperative", "strategic-core", "llm-core"]
        assert cat["regimes"] == ["none", "norms", "coordinated", "both"]
        assert (await gm.get("/health")).json()["status"] == "ok"

    run(scenario, tmp_path)


def test_session_is_recorded_and_served(tmp_path: Path) -> None:
    async def scenario(gm: httpx.AsyncClient, netsim: NetsimClient, bus: InMemoryBus) -> None:
        resp = await gm.post(
            "/v1/session/start",
            json={
                "scenario": "S2a",
                "agents": "strategic-core",
                "regime": "both",
                "players": ["core"],
                "speed": 5,
            },
        )
        assert resp.status_code == 200, resp.text
        modes = resp.json()["modes"]
        assert modes["players"] == ["core"] and modes["remediation"] == "coordinated"
        sim = await netsim.state()
        assert sim["running"] and sim["speed"] == 5 and sim["modes"]["players"] == ["core"]
        await gm.post("/v1/control/pause")
        await netsim.step(20)
        await asyncio.sleep(0.1)
        live = (await gm.get("/v1/live/events", params={"since": 0})).json()
        assert live["header"]["scenario"] == "S2a"
        assert live["header"]["modes"]["agents"]["core"] == "strategic"
        assert live["header"]["topology"]["nfs"]
        first = live["events"][0]
        assert first["seq"] == 1 and first["data"]["type"] == "scenario-started"
        assert any(e["data"].get("type") == "kpi-snapshot" for e in live["events"])
        more = (await gm.get("/v1/live/events", params={"since": live["next"]})).json()
        assert more["events"] == [] and more["next"] == live["next"]
        (rec,) = (await gm.get("/v1/recordings")).json()
        assert rec["source"] == "live" and rec["name"].endswith("-S2a-live.jsonl")
        assert rec["title"].startswith("S2a: core strategic; N1+N2+N3; coordinated; played")
        await gm.post("/v1/control/pause")  # flushes nothing, but the file has the header
        body = (await gm.get(f"/v1/recordings/{rec['name']}")).json()
        assert body["header"]["scenario"] == "S2a"
        assert (await gm.get("/v1/recordings/..%2Fsecret.jsonl")).status_code == 404
        assert (
            await gm.post("/v1/session/start", json={"scenario": "S2a", "regime": "nope"})
        ).status_code == 422
        bad = await gm.post("/v1/session/start", json={"scenario": "S2a", "players": ["x"]})
        assert bad.status_code == 422

    run(scenario, tmp_path)


def _request(decision_id: str = "agent-core-d001") -> AclMessage:
    return AclMessage(
        protocol=Protocol.GAME,
        performative=Performative.REQUEST,
        sender="agent-core",
        receiver="game-master",
        content={
            "type": "decision-request",
            "decision_id": decision_id,
            "kind": "answer",
            "prompt": "Is the AMF slow?",
            "options": [{"id": "truth", "label": "Answer true"}, {"id": "lie", "label": "Lie"}],
            "default": "lie",
        },
    )


def test_player_decisions_pause_the_simulation(tmp_path: Path) -> None:
    async def scenario(gm: httpx.AsyncClient, netsim: NetsimClient, bus: InMemoryBus) -> None:
        await netsim.resume()
        await bus.publish(Streams.MAS_ACL, _request())
        await asyncio.sleep(0.1)
        (pending,) = (await gm.get("/v1/decisions")).json()["pending"]
        assert pending["decision_id"] == "agent-core-d001"
        state = (await gm.get("/v1/state")).json()
        assert state["pending"] == 1 and state["paused_for_player"]
        assert not state["sim"]["running"]
        bad = await gm.post("/v1/decisions/agent-core-d001", json={"choice": "maybe"})
        assert bad.status_code == 409
        ok = await gm.post("/v1/decisions/agent-core-d001", json={"choice": "truth"})
        assert ok.status_code == 200 and ok.json()["choice"] == "truth"
        assert (await netsim.state())["running"]
        msgs = [AclMessage.model_validate(m.data) for m in await bus.read_range(Streams.MAS_ACL)]
        decision = msgs[-1]
        assert decision.receiver == "agent-core" and decision.content["choice"] == "truth"
        assert decision.in_reply_to == msgs[0].msg_id
        hist = (await gm.get("/v1/decisions")).json()
        assert hist["pending"] == [] and hist["history"][0]["by"] == "player"
        gone = await gm.post("/v1/decisions/agent-core-d001", json={"choice": "truth"})
        assert gone.status_code == 409

    run(scenario, tmp_path)


def test_scripted_desk_and_expiry() -> None:
    async def go() -> None:
        bus = InMemoryBus()
        desk = PlayerDesk("game-master", bus, chooser=lambda req: None)
        await desk.on_message(_request())
        assert desk.pending == {} and desk.history[0]["choice"] == "lie"  # default
        manual = PlayerDesk("game-master", bus)
        assert manual.accepts(_request())
        await manual.on_message(_request("d2"))
        expired = AclMessage(
            protocol=Protocol.GAME,
            performative=Performative.INFORM,
            sender="agent-core",
            receiver="game-master",
            content={"type": "decision-expired", "decision_id": "d2", "choice": "lie"},
        )
        await manual.on_message(expired)
        assert manual.pending == {} and manual.history[0]["by"] == "timeout"
        await manual.on_tick(400.0)
        await manual.on_message(_request("d3"))
        await manual.on_tick(60.0)  # the scenario was started again
        assert manual.pending == {}
        try:
            await manual.decide("d2", "truth")
        except DecisionError:
            pass
        else:  # pragma: no cover
            raise AssertionError("expired decision accepted")

    asyncio.run(go())


def _notice(notice: str, **content: object) -> AclMessage:
    return AclMessage(
        protocol=Protocol.GAME,
        performative=Performative.INFORM,
        sender="agent-core",
        receiver="game-master",
        content={
            "type": notice,
            "decision_id": "agent-core-l001",
            "agent": "agent-core",
            **content,
        },
    )


def test_llm_deliberations_pause_the_simulation(tmp_path: Path) -> None:
    async def scenario(gm: httpx.AsyncClient, netsim: NetsimClient, bus: InMemoryBus) -> None:
        await netsim.resume()
        await bus.publish(Streams.MAS_ACL, _notice("deliberation-started", kind="answer"))
        await asyncio.sleep(0.1)
        state = (await gm.get("/v1/state")).json()
        assert state["paused_for_player"] and not state["sim"]["running"]
        await bus.publish(
            Streams.MAS_ACL,
            _notice("deliberation", kind="answer", choice="truth", reasoning="checked"),
        )
        await asyncio.sleep(0.1)
        assert (await netsim.state())["running"]
        hist = (await gm.get("/v1/decisions")).json()["history"]
        assert hist[-1]["by"] == "llm" and hist[-1]["reasoning"] == "checked"

    run(scenario, tmp_path)
