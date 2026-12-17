from netsim.engine import Simulator, StaticEffects
from netsim.observability import AlarmManager, PrometheusMetrics
from netsim.settings import NetsimSettings, load_topology
from prometheus_client import generate_latest

from mvrca_common.schemas import EventType


def test_metrics_exposition_contains_core_series(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    metrics = PrometheusMetrics()
    for _ in range(3):
        metrics.observe(sim, sim.step())
    text = generate_latest(metrics.registry).decode()
    for name in [
        "netsim_kpi_success_ratio",
        "netsim_nf_cpu_utilization",
        "netsim_ue_state",
        "netsim_procedure_attempts_total",
        "netsim_link_messages_rate",
        "netsim_nf_info",
        "netsim_ue_registered_ratio",
    ]:
        assert name in text
    assert 'nf="amf"' in text and 'vendor="vendor-c"' in text
    # tier-2 internals are not exported (ADR-0005)
    for internal in ["memory", "queue_depth", "loss_ratio", "retransmissions"]:
        assert internal not in text


def test_alarm_raises_after_hold_time_and_clears(settings: NetsimSettings) -> None:
    sim = Simulator(load_topology(settings), settings)
    alarms = AlarmManager(settings.alarms)
    for _ in range(5):
        alarms.evaluate(sim.step().snapshot)
    overload = StaticEffects(ausf={"capacity_factor": 0.01})
    sim.effects.append(overload)
    raised = []
    for _ in range(20):
        raised += [
            a for e, a in alarms.evaluate(sim.step().snapshot) if e == EventType.ALARM_RAISED
        ]
    assert any(a.rule == "NF_OVERLOAD" and a.target == "ausf" for a in raised)
    assert any(a.rule == "REG_SR_DEGRADED" for a in raised)
    sim.effects.remove(overload)
    cleared = []
    for _ in range(120):
        cleared += [
            a for e, a in alarms.evaluate(sim.step().snapshot) if e == EventType.ALARM_CLEARED
        ]
    assert any(a.rule == "NF_OVERLOAD" and a.target == "ausf" for a in cleared)
