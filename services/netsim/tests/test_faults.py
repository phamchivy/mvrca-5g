import asyncio

import pytest
from netsim.engine import Simulator
from netsim.faults import FaultError, FaultManager, load_catalog, load_scenarios
from netsim.runtime import Runtime
from netsim.settings import NetsimSettings, faults_path, load_topology, scenarios_path

from mvrca_common.schemas import EventType


@pytest.fixture
def sim(settings: NetsimSettings) -> Simulator:
    settings.ue.population = 100_000
    return Simulator(load_topology(settings), settings)


@pytest.fixture
def faults(settings: NetsimSettings, sim: Simulator) -> FaultManager:
    manager = FaultManager(load_catalog(faults_path(settings)))
    sim.effects.append(manager)
    return manager


def run(sim: Simulator, ticks: int) -> None:
    for _ in range(ticks):
        sim.step()


def test_catalogue_and_scenarios_load(settings: NetsimSettings) -> None:
    catalog = load_catalog(faults_path(settings))
    scenarios = load_scenarios(scenarios_path(settings))
    for s in scenarios.values():
        for ev in s.events:
            assert ev.fault in catalog, f"{s.scenario_id}: unknown fault {ev.fault}"
        assert set(s.ground_truth) <= set(catalog)
    # S2a and S2b show the same changes in the same order
    a = [catalog[e.fault].targets for e in scenarios["S2a"].events]
    b = [catalog[e.fault].targets for e in scenarios["S2b"].events]
    assert a == b


def test_f1_upgrade_degrades_amf_and_rollback_clears_it(
    sim: Simulator, faults: FaultManager
) -> None:
    run(sim, 10)
    inst = faults.inject(sim, "F1")
    assert sim.nfs["amf"].version == "1.4.0"
    run(sim, 300)
    amf = sim.nfs["amf"]
    assert amf.capacity_factor == pytest.approx(0.3, abs=0.01)
    assert amf.extra_memory_mb > 1000
    assert sim.history[-1].nfs["amf"].cpu_utilization > 0.99
    assert inst.active
    # an action rolls back the version: the fault clears and records who did it
    amf.set_version(sim.sim_time, "1.3.2", "action-rollback-1")
    run(sim, 1)
    assert not inst.active and inst.cleared_by == "action-rollback-1"
    run(sim, 1)
    assert sim.nfs["amf"].capacity_factor == 1.0
    events = [e for e, _ in faults.drain_events()]
    assert events == [EventType.FAULT_INJECTED, EventType.FAULT_CLEARED]


def test_benign_change_has_same_tier1_signature_but_no_effect(
    sim: Simulator, faults: FaultManager
) -> None:
    run(sim, 10)
    faults.inject(sim, "C1")
    run(sim, 300)
    snap = sim.history[-1]
    assert snap.nfs["amf"].version == "1.4.0"
    assert snap.nfs["amf"].cpu_utilization < 0.8
    assert snap.network.registration_success_ratio > 0.97


def test_f2_route_change_loses_n2_and_revert_clears(sim: Simulator, faults: FaultManager) -> None:
    run(sim, 10)
    inst = faults.inject(sim, "F2")
    run(sim, 200)
    link = sim.links["n2-gnb-1"]
    assert link.config["route"] == "rt-118"
    assert link.loss_ratio == pytest.approx(0.5)
    assert sum(lk.ng_resets_total for lk in sim.links.values()) > 0
    worst = min(s.network.registration_success_ratio for s in list(sim.history)[-120:])
    assert worst < 0.7
    for name in inst.targets:
        sim.links[name].set_config(sim.sim_time, "route", "rt-117", "action-revert-1")
    run(sim, 2)
    assert not inst.active and inst.cleared_by == "action-revert-1"
    assert sim.links["n2-gnb-1"].loss_ratio == 0.0


def test_f3_clears_on_failover(sim: Simulator, faults: FaultManager) -> None:
    run(sim, 10)
    inst = faults.inject(sim, "F3")
    run(sim, 150)
    assert sim.nfs["udr"].extra_latency_ms == pytest.approx(2000)
    sim.nfs["udr"].set_config(sim.sim_time, "db_primary", "udr-db-b", "action-failover-1")
    run(sim, 2)
    assert not inst.active and inst.cleared_by == "action-failover-1"


def test_f6_context_loss_triggers_storm_and_expires(sim: Simulator, faults: FaultManager) -> None:
    run(sim, 10)
    inst = faults.inject(sim, "F6", caused_by="action-rollback-7", params={"window_s": 30})
    assert inst.params["ues"] > 40_000
    assert inst.caused_by == "action-rollback-7"
    run(sim, 40)
    assert not inst.active and inst.cleared_by == "expired"


def test_inject_validates_fault_and_targets(sim: Simulator, faults: FaultManager) -> None:
    with pytest.raises(FaultError):
        faults.inject(sim, "F99")
    with pytest.raises(FaultError):
        faults.inject(sim, "F2", targets=["amf"])


def test_scenario_replays_events_on_time(settings: NetsimSettings) -> None:
    async def go() -> Runtime:
        rt = Runtime(settings)
        run_ = await rt.start_scenario("S2b")
        assert rt.sim.tick == 60  # warm-up
        assert rt.seed == 202
        for _ in range(100):
            await rt.tick()
        assert [f.fault_id for f in rt.faults.instances] == ["F2", "C1"]
        assert run_.fired[0][0] == pytest.approx(run_.started_at + 59)
        return rt

    rt = asyncio.run(go())
    assert rt.sim.nfs["amf"].version == "1.4.0"


def test_scenarios_are_reproducible(settings: NetsimSettings) -> None:
    async def go() -> float:
        rt = Runtime(settings)
        await rt.start_scenario("S1")
        for _ in range(200):
            await rt.tick()
        return rt.sim.history[-1].network.pdu_success_ratio

    assert asyncio.run(go()) == asyncio.run(go())


def test_scenario_warmup_is_not_observed(settings: NetsimSettings) -> None:
    from prometheus_client import generate_latest

    async def go() -> Runtime:
        rt = Runtime(settings)
        await rt.start_scenario("S1")
        return rt

    rt = asyncio.run(go())
    assert rt.sim.tick == 60
    text = generate_latest(rt.metrics.registry).decode()
    assert "netsim_procedure_attempts_total{" not in text
    assert rt.alarms.active() == []
