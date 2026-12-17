from netsim.engine import Simulator, StaticEffects
from netsim.settings import NetsimSettings, load_topology


def run(sim: Simulator, ticks: int) -> None:
    for _ in range(ticks):
        sim.step()


def test_steady_state_is_healthy(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    run(sim, 300)
    snap = sim.history[-1]
    assert snap.network.registration_success_ratio > 0.99
    assert snap.network.pdu_success_ratio > 0.99
    assert snap.network.ue_retrying == 0
    assert max(m.cpu_utilization for m in snap.nfs.values()) < 0.8
    registered = [s.network.ue_registered for s in list(sim.history)[-100:]]
    assert max(registered) - min(registered) < 0.02 * settings.ue.population


def test_mass_reregistration_creates_a_storm_and_recovers(settings: NetsimSettings) -> None:
    settings.ue.population = 100_000
    sim = Simulator(load_topology(settings), settings)
    run(sim, 60)
    moved = sim.force_reregistration(0.5, window_s=30)
    assert moved > 40_000
    worst = 1.0
    peak_cpu = 0.0
    for _ in range(90):
        r = sim.step()
        worst = min(worst, r.snapshot.network.registration_success_ratio)
        peak_cpu = max(peak_cpu, r.snapshot.nfs["amf"].cpu_utilization)
        assert r.failures or r.snapshot.network.registration_success_ratio > 0.99
    assert worst < 0.5
    assert peak_cpu > 0.99
    run(sim, 240)
    assert sim.history[-1].network.registration_success_ratio > 0.99


def test_same_seed_same_result(settings: NetsimSettings) -> None:
    a = Simulator(load_topology(settings), settings)
    b = Simulator(load_topology(settings), settings)
    run(a, 50)
    run(b, 50)
    assert a.history[-1] == b.history[-1]


def test_load_multiplier_raises_load(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    run(sim, 30)
    base = sim.history[-1].nfs["smf"].offered
    sim.load_multiplier = 3.0
    run(sim, 30)
    assert sim.history[-1].nfs["smf"].offered > 1.5 * base


def test_failures_are_attributed_to_overloaded_element(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    run(sim, 10)
    sim.effects.append(StaticEffects(ausf={"capacity_factor": 0.01}))
    totals: dict[str, float] = {}
    for _ in range(20):
        r = sim.step()
        for (_proc, element, _cause), n in r.failures.items():
            totals[element] = totals.get(element, 0.0) + n
    assert max(totals, key=lambda e: totals[e]) == "ausf"


def test_effect_hooks_reset_every_tick(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    hooks = StaticEffects(udr={"extra_latency_ms": 2000.0})
    sim.effects.append(hooks)
    run(sim, 5)
    assert sim.nfs["udr"].extra_latency_ms == 2000.0
    sim.effects.remove(hooks)
    run(sim, 1)
    assert sim.nfs["udr"].extra_latency_ms == 0.0


def test_slow_database_blocks_callers_with_low_cpu(settings: NetsimSettings) -> None:
    """F3 mechanism: a slow UDR holds the workers of its synchronous callers
    (UDM, SMF via UDM/PCF); they drop requests while their CPU is low, and
    AMF's response time (seen in tier 1) rises."""
    settings.ue.population = 100_000
    sim = Simulator(load_topology(settings), settings)
    run(sim, 30)
    base_amf = sim.history[-1].nfs["amf"].latency_ms
    sim.effects.append(StaticEffects(udr={"extra_latency_ms": 2000.0}))
    run(sim, 90)
    last = list(sim.history)[-30:]

    def mean(nf: str, attr: str) -> float:
        return sum(getattr(s.nfs[nf], attr) for s in last) / len(last)

    assert mean("udm", "drop_ratio") + mean("smf", "drop_ratio") > 0.05
    assert mean("udm", "cpu_utilization") < 0.5
    assert mean("smf", "cpu_utilization") < 0.5
    assert last[-1].nfs["amf"].latency_ms > base_amf + 1000
    assert sum(s.network.pdu_success_ratio for s in last) / len(last) < 0.9


def test_n2_loss_fails_registrations_at_the_gnb(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    run(sim, 10)
    sim.effects.append(StaticEffects(**{f"n2-gnb-{i}": {"loss_ratio": 0.6} for i in (1, 2, 3)}))
    totals: dict[tuple[str, str], float] = {}
    for _ in range(30):
        r = sim.step()
        for (_proc, element, cause), n in r.failures.items():
            totals[(element, cause)] = totals.get((element, cause), 0.0) + n
    assert sim.history[-1].network.registration_success_ratio < 0.8
    observers = {e for e, _ in totals}
    assert not any(e.startswith("n2-") for e in observers)  # links are not observers
    assert any(c in ("ngap_sctp_retx_exhausted", "ue_timer_expiry") for _, c in totals)


def test_ng_reset_triggers_reregistration_on_one_gnb(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    run(sim, 5)
    moved = sim.ng_reset("n2-gnb-2", fraction=0.2, window_s=10)
    assert moved > 0
    assert sim.populations["gnb-2"].retrying == moved
    assert sim.populations["gnb-1"].retrying == 0
    run(sim, 1)
    assert sim.history[-1].links["n2-gnb-2"].ng_resets_recent == 1
