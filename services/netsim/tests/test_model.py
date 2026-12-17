import numpy as np
import pytest
from netsim.nf import NetworkFunction
from netsim.procedures import resolve_paths
from netsim.settings import NetsimSettings, load_topology
from netsim.transport import Link
from netsim.ue import UePopulation


def make_nf(**kw: float) -> NetworkFunction:
    base = dict(
        name="ausf",
        nf_type="AUSF",
        domain="subdata",
        vendor="d",
        replicas=1,
        capacity_per_replica=100.0,
        base_latency_ms=10.0,
        timeout_ms=1000.0,
    )
    base.update(kw)
    return NetworkFunction(**base)  # type: ignore[arg-type]


def test_nf_under_capacity_has_no_drops() -> None:
    nf = make_nf()
    nf.update(50, 1.0)
    assert nf.drop_ratio == 0
    assert nf.cpu_utilization == pytest.approx(0.5)
    assert nf.latency_ms == pytest.approx(10.0)


def test_nf_overload_drops_beyond_timeout_window() -> None:
    nf = make_nf()
    for _ in range(5):
        nf.update(300, 1.0)
    assert nf.cpu_utilization == pytest.approx(1.0)
    assert nf.backlog == pytest.approx(100.0)  # capacity * timeout
    assert nf.drop_ratio > 0.4
    assert nf.latency_ms == pytest.approx(1010.0)


def test_nf_error_ratio_combines_with_drops() -> None:
    nf = make_nf(error_ratio=0.2)
    nf.update(50, 1.0)
    assert nf.fail_ratio == pytest.approx(0.2)


def test_n2_loss_adds_backoff_delay_and_rare_failures() -> None:
    link = Link("n2", "N2", "gnb-1", "amf", "transport", "b", base_latency_ms=2)
    link.loss_ratio = 0.2
    link.update(100, 1.0)
    # RTO doubles on each retransmission: sum p^k * 1000 * 2^(k-1), k = 1..5
    expected = sum(0.2**k * 1000 * 2 ** (k - 1) for k in range(1, 6))
    assert link.latency_ms == pytest.approx(2 + expected)
    assert link.retransmissions == pytest.approx(25.0)
    assert link.fail_ratio == pytest.approx(0.2**6)
    link.reset_effects()
    assert link.loss_ratio == 0.0


def test_worker_pool_limits_capacity_when_dependency_is_slow() -> None:
    nf = make_nf(max_inflight=100.0, depends_on=["udr"])  # type: ignore[arg-type]
    nf.downstream_ms = 990.0  # hold time 1 s -> 100 requests/s
    for _ in range(5):
        nf.update(150, 1.0)
    assert nf.effective_capacity == pytest.approx(100.0)
    assert nf.cpu_utilization == pytest.approx(1.0)  # capacity 100 = CPU capacity here
    nf2 = make_nf(capacity_per_replica=400.0, max_inflight=100.0, depends_on=["udr"])  # type: ignore[arg-type]
    nf2.downstream_ms = 990.0
    for _ in range(5):
        nf2.update(150, 1.0)
    assert nf2.drop_ratio > 0.15
    assert nf2.cpu_utilization == pytest.approx(0.25)  # waiting, not computing
    assert nf2.response_ms > 1000


def test_version_history_and_previous_version() -> None:
    nf = make_nf(version="1.3.2")  # type: ignore[arg-type]
    nf.set_version(100.0, "1.4.0", "upgrade")
    assert nf.previous_version() == "1.3.2"
    assert [v for _, v, _ in nf.version_history] == ["1.3.2", "1.4.0"]


def test_paths_resolve_placeholders(settings: NetsimSettings) -> None:
    paths = resolve_paths(settings.procedures, load_topology(settings))
    reg = [s.element for s in paths[("registration", "gnb-2")]]
    assert reg[:3] == ["gnb-2", "n2-gnb-2", "amf"]
    assert "ausf" in reg


def test_population_retries_then_backs_off(settings: NetsimSettings) -> None:
    cfg = settings.ue
    pop = UePopulation("gnb-1", 1000, cfg, np.random.default_rng(0), 1.0)
    moved = pop.force_reregistration(tick=0, fraction=1.0, window_s=2)
    assert moved == pop.size - pop.deregistered
    assert pop.retrying == moved
    # every attempt fails: UEs walk through max_attempts and land in back-off
    for tick in range(1, 200):
        d = pop.begin_tick(tick)
        pop.apply_registration(tick, d.registration, p_success=0.0, p_reject=0.0)
    # only UEs that started attaching in the last few ticks are still retrying
    assert pop.retrying < 0.01 * pop.size
    assert pop.backoff >= moved
    assert pop.registered < 50


def test_population_nas_reject_uses_t3346(settings: NetsimSettings) -> None:
    pop = UePopulation("gnb-1", 1000, settings.ue, np.random.default_rng(0), 1.0)
    pop.force_reregistration(tick=0, fraction=0.5, window_s=2)
    for tick in range(1, 5):
        d = pop.begin_tick(tick)
        pop.apply_registration(tick, d.registration, p_success=1.0, p_reject=1.0)
    due = sorted(pop._backoff)
    assert due and min(due) >= settings.ue.t3346_min_s
