import asyncio

import pytest
from fastapi.testclient import TestClient
from netsim.actions import ActionError, ActionForbiddenError
from netsim.api import create_app
from netsim.evidence import Tier2Error, Tier2ForbiddenError
from netsim.runtime import Runtime
from netsim.settings import NetsimSettings

from mvrca_common.schemas import EventType, EvidenceKind


@pytest.fixture
def rt(settings: NetsimSettings) -> Runtime:
    settings.ue.population = 100_000
    return Runtime(settings)


def ticks(rt: Runtime, n: int) -> None:
    async def go() -> None:
        for _ in range(n):
            await rt.tick()

    asyncio.run(go())


def events(rt: Runtime) -> list[EventType]:
    return [e for e, _, _ in rt.ctx.drain()]


# ------------------------------------------------------------------ probes
def test_probe_requires_ownership_and_applicability(rt: Runtime) -> None:
    ticks(rt, 20)
    with pytest.raises(Tier2ForbiddenError):
        rt.tier2.probe("transport", "amf", EvidenceKind.COUNTERS)
    with pytest.raises(Tier2Error):
        rt.tier2.probe("core", "amf", EvidenceKind.PCAP)
    with pytest.raises(Tier2Error):
        rt.tier2.probe("core", "nowhere", EvidenceKind.COUNTERS)
    assert rt.tier2.kinds_for("n2-gnb-1") == [
        EvidenceKind.COUNTERS,
        EvidenceKind.CONFIG_HISTORY,
        EvidenceKind.PCAP,
    ]


def test_probe_returns_hashed_evidence_and_costs_load(rt: Runtime) -> None:
    ticks(rt, 30)
    item = rt.tier2.probe("core", "amf", EvidenceKind.DEBUG_LOG, actor="core-agent")
    assert item.window == (1.0, 30.0)
    assert item.data["lines"][0].endswith("build 1.3.2 started")
    assert len(item.content_hash()) == 64
    assert rt.ctx.store.get(item.evidence_id) is item
    assert events(rt) == [EventType.PROBE_EXECUTED]
    ticks(rt, 1)
    assert rt.sim.nfs["amf"].capacity_factor == pytest.approx(0.85)  # debug logging on
    ticks(rt, 130)
    assert rt.sim.nfs["amf"].capacity_factor == 1.0


def test_tier2_discriminates_f1_from_f2(rt: Runtime) -> None:
    ticks(rt, 10)
    rt.inject("F1")
    ticks(rt, 300)
    mem = rt.tier2.probe("core", "amf", EvidenceKind.MEMORY_STATE).data
    assert mem["heap_growth_mb_per_min"] > 300
    trace = rt.tier2.probe("core", "amf", EvidenceKind.TRACE).data
    assert trace["summary"]["internal_share"] > 0.5
    n2 = rt.tier2.probe("transport", "n2-gnb-1", EvidenceKind.COUNTERS).data
    assert max(b["loss_ratio"] for b in n2["buckets"]) == 0.0

    other = Runtime(rt.settings)
    ticks(other, 10)
    other.inject("F2")
    ticks(other, 200)
    n2 = other.tier2.probe("transport", "n2-gnb-1", EvidenceKind.COUNTERS).data
    assert max(b["loss_ratio"] for b in n2["buckets"]) == pytest.approx(0.5, abs=0.01)
    history = other.tier2.probe("transport", "n2-gnb-1", EvidenceKind.CONFIG_HISTORY).data
    assert [h["value"] for h in history["history"]] == ["rt-117", "rt-118"]
    mem = other.tier2.probe("core", "amf", EvidenceKind.MEMORY_STATE).data
    assert abs(mem["heap_growth_mb_per_min"]) < 300


def test_f3_trace_shows_amf_waiting(rt: Runtime) -> None:
    ticks(rt, 10)
    rt.inject("F3")
    ticks(rt, 200)
    trace = rt.tier2.probe("core", "amf", EvidenceKind.TRACE).data
    assert trace["summary"]["internal_share"] < 0.5
    assert trace["summary"]["slowest_dependency"] in {"ausf", "udm"}
    log = rt.tier2.probe("subdata", "udr", EvidenceKind.DEBUG_LOG).data["lines"]
    assert any("slow query" in line and "udr-db-a" in line for line in log)


# ----------------------------------------------------------------- actions
def test_rollback_clears_f1_destroys_evidence_and_induces_f6(rt: Runtime) -> None:
    ticks(rt, 10)
    f1 = rt.inject("F1")
    ticks(rt, 300)
    with pytest.raises(ActionForbiddenError):
        rt.actions.execute("transport", "rollback", ["amf"])
    record = rt.actions.execute("core", "rollback", ["amf"], actor="core-agent")
    assert rt.sim.nfs["amf"].version == "1.3.2"
    assert record.evidence_destroyed[0].element == "amf"
    assert record.evidence_destroyed[0].preserved_by is None
    assert EvidenceKind.MEMORY_STATE in record.evidence_destroyed[0].kinds
    assert len(record.induced_faults) == 1
    f6 = rt.faults.get(record.induced_faults[0])
    assert f6.fault_id == "F6" and f6.caused_by == record.action_id
    assert set(events(rt)) >= {EventType.EVIDENCE_DESTROYED, EventType.ACTION_EXECUTED}
    ticks(rt, 2)
    assert not f1.active and f1.cleared_by == record.action_id
    # history restarts: a probe now only sees the time since the rollback
    item = rt.tier2.probe("core", "amf", EvidenceKind.COUNTERS)
    assert item.window is not None and item.window[0] >= record.sim_time
    with pytest.raises(ActionError):
        rt.actions.execute("core", "rollback", ["udm"])  # no previous version


def test_snapshot_before_rollback_preserves_evidence(rt: Runtime) -> None:
    ticks(rt, 10)
    rt.inject("F1")
    ticks(rt, 200)
    snap, items = rt.tier2.snapshot("core", "amf", actor="core-agent")
    assert {i.kind for i in items} == set(rt.tier2.kinds_for("amf"))
    record = rt.actions.execute("core", "rollback", ["amf"])
    assert record.evidence_destroyed[0].preserved_by == snap.snapshot_id
    mem = next(i for i in items if i.kind == EvidenceKind.MEMORY_STATE)
    assert mem.data["heap_growth_mb_per_min"] > 300  # the copy survives


def test_scale_out_applies_after_startup_and_keeps_evidence(rt: Runtime) -> None:
    ticks(rt, 10)
    record = rt.actions.execute("core", "scale_out", ["amf"])
    assert not record.evidence_destroyed
    ticks(rt, 80)
    assert rt.sim.nfs["amf"].replicas == 2
    ticks(rt, 15)
    assert rt.sim.nfs["amf"].replicas == 4
    assert rt.sim.nfs["amf"].max_inflight == pytest.approx(8000)


def test_overload_control_rejects_and_backs_off(rt: Runtime) -> None:
    ticks(rt, 10)
    with pytest.raises(ActionError):
        rt.actions.execute("core", "overload_control", ["smf"])
    rt.actions.execute("core", "overload_control", ["amf"], {"reject_ratio": 0.5})
    ticks(rt, 60)
    assert rt.sim.history[-1].network.ue_backoff > 0
    assert rt.sim.history[-1].nfs["ausf"].offered < rt.sim.history[5].nfs["ausf"].offered


def test_revert_route_and_failover_clear_their_faults(rt: Runtime) -> None:
    ticks(rt, 10)
    f2 = rt.inject("F2")
    f3 = rt.inject("F3")
    ticks(rt, 60)
    rec = rt.actions.execute("transport", "revert_route", ["n2-gnb-1", "n2-gnb-2", "n2-gnb-3"])
    rt.actions.execute("subdata", "failover", ["udr"])
    ticks(rt, 2)
    assert not f2.active and f2.cleared_by == rec.action_id
    assert not f3.active
    assert rt.sim.nfs["udr"].config["db_primary"] == "udr-db-b"
    assert not rt.ctx.store.destroyed  # neither action destroys evidence


# --------------------------------------------------------------------- API
def test_tier2_and_action_api(settings: NetsimSettings) -> None:
    app = create_app(settings, start_loop=False)
    core = {"X-Domain-Token": "dev-core", "X-Actor": "core-agent"}
    with TestClient(app) as client:
        client.post("/v1/control/step", json={"ticks": 30})
        catalog = client.get("/v1/tier2/catalog").json()
        assert {p["kind"] for p in catalog["probes"]} >= {"counters", "debug-log", "pcap"}

        body = {"target": "amf", "kind": "counters", "window_s": 60}
        assert client.post("/v1/tier2/core/probe", json=body).status_code == 401
        assert (
            client.post(
                "/v1/tier2/core/probe", json=body, headers={"X-Domain-Token": "dev-ran"}
            ).status_code
            == 401
        )
        r = client.post("/v1/tier2/core/probe", json=body, headers=core)
        assert r.status_code == 201
        ev = r.json()
        assert ev["item"]["requested_by"] == "core-agent" and len(ev["hash"]) == 64
        r = client.post("/v1/tier2/core/probe", json={**body, "target": "udr"}, headers=core)
        assert r.status_code == 403
        r = client.post("/v1/tier2/core/probe", json={**body, "kind": "pcap"}, headers=core)
        assert r.status_code == 400

        snap = client.post("/v1/tier2/core/snapshot", json={"target": "amf"}, headers=core)
        assert snap.status_code == 201 and len(snap.json()["items"]) >= 5
        mine = client.get("/v1/tier2/core/evidence", headers=core).json()
        assert len(mine) == 1 + len(snap.json()["items"])
        eid = ev["item"]["evidence_id"]
        assert (
            client.get(f"/v1/tier2/core/evidence/{eid}", headers=core).json()["hash"] == ev["hash"]
        )
        sub = {"X-Domain-Token": "dev-subdata"}
        assert client.get(f"/v1/tier2/subdata/evidence/{eid}", headers=sub).status_code == 404
        assert len(client.get("/v1/evidence").json()) == len(mine)

        actions = {a["id"] for a in client.get("/v1/actions/catalog").json()}
        assert {"rollback", "scale_out", "revert_route", "failover"} <= actions
        assert (
            client.post("/v1/actions/core/teleport", json={"targets": ["amf"]}, headers=core)
        ).status_code == 404
        client.post("/v1/faults", json={"fault": "C1"})
        r = client.post("/v1/actions/core/rollback", json={"targets": ["amf"]}, headers=core)
        assert r.status_code == 201
        record = r.json()
        assert record["actor"] == "core-agent" and record["induced_faults"]
        assert record["evidence_destroyed"][0]["preserved_by"] == snap.json()["snapshot_id"]
        assert client.get("/v1/actions").json()[0]["action_id"] == record["action_id"]
        assert client.get("/v1/evidence/destroyed").json()[0]["element"] == "amf"
        r = client.post("/v1/actions/core/scale_out", json={"targets": ["amf"]}, headers=core)
        assert client.get("/v1/actions/pending").json()[0]["what"].startswith("amf")
        client.post("/v1/control/step", json={"ticks": 1})
        assert 'netsim_actions_total{action="rollback"' in client.get("/metrics/").text
