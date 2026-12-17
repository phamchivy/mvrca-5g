"""Tier-1 metrics in Prometheus format (served on /metrics, ADR-0004).

Only what the operator's central management collects (ADR-0005): no NF
internals (queues, memory) and no transport internals (loss, retransmissions).
"""

from __future__ import annotations

from collections import Counter as Tally

from prometheus_client import CollectorRegistry, Counter, Gauge

from mvrca_common.schemas import Alarm, AlarmSeverity
from netsim.engine import Simulator, TickResult

NF_LABELS = ["nf", "nf_type", "domain", "vendor"]
LINK_LABELS = ["link", "interface", "gnb"]


class PrometheusMetrics:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        r = self.registry = registry or CollectorRegistry()
        self.sim_time = Gauge("netsim_sim_time_seconds", "Simulated time", registry=r)
        self.ue_state = Gauge("netsim_ue_state", "UEs per NAS state", ["gnb", "state"], registry=r)
        self.sessions = Gauge(
            "netsim_pdu_sessions_active", "Active PDU sessions", ["gnb"], registry=r
        )
        self.success_ratio = Gauge(
            "netsim_kpi_success_ratio",
            "Procedure success ratio over the last tick",
            ["procedure"],
            registry=r,
        )
        self.throughput = Gauge(
            "netsim_n3_throughput_mbps", "Total user-plane throughput on N3", registry=r
        )
        self.nf = {
            name: Gauge(f"netsim_nf_{name}", help_, NF_LABELS, registry=r)
            for name, help_ in [
                ("cpu_utilization", "Served load / CPU capacity"),
                ("latency_ms", "Response time seen by callers (incl. downstream)"),
                ("drop_ratio", "Share of offered load timed out"),
                ("replicas", "Running replicas"),
                ("offered_rate", "Offered load in service units per second"),
                ("capacity", "Dimensioned capacity in service units per second"),
            ]
        }
        self.link = {
            name: Gauge(f"netsim_link_{name}", help_, LINK_LABELS, registry=r)
            for name, help_ in [
                ("messages_rate", "Messages offered per second"),
                ("throughput_mbps", "User-plane throughput (N3)"),
            ]
        }
        self.attempts = Counter(
            "netsim_procedure_attempts", "Procedure attempts", ["procedure"], registry=r
        )
        self.successes = Counter(
            "netsim_procedure_success", "Successful procedures", ["procedure"], registry=r
        )
        self.failures = Counter(
            "netsim_procedure_failures",
            "Failed procedures by failing element and cause",
            ["procedure", "element", "cause"],
            registry=r,
        )
        self.dropped = Counter(
            "netsim_nf_dropped_units", "Service units timed out", ["nf"], registry=r
        )
        self.ng_resets = Counter(
            "netsim_ng_resets", "NG association resets (N2)", ["link", "gnb"], registry=r
        )
        self.nf_version = Gauge(
            "netsim_nf_info", "NF software version (value 1)", [*NF_LABELS, "version"], registry=r
        )
        self.ue_registered_ratio = Gauge(
            "netsim_ue_registered_ratio", "Registered UEs / subscriber base", registry=r
        )
        self.actions = Counter(
            "netsim_actions",
            "Remediation actions executed (visible in the operator's change log)",
            ["domain", "action", "target"],
            registry=r,
        )
        self._ng_seen: dict[str, int] = {}
        self._versions: dict[str, tuple[str, ...]] = {}
        self.alarms = Gauge("netsim_alarms_active", "Active alarms", ["severity"], registry=r)

    def record_action(self, record: dict[str, object]) -> None:
        targets = record.get("targets") or []
        for t in targets if isinstance(targets, list) else []:
            self.actions.labels(str(record.get("domain")), str(record.get("action")), str(t)).inc()

    def reset_sim_state(self) -> None:
        """Called when the simulator is rebuilt (counters stay monotonic)."""
        self._ng_seen.clear()

    def observe(self, sim: Simulator, result: TickResult) -> None:
        snap = result.snapshot
        self.sim_time.set(snap.sim_time)
        for g, pop in sim.populations.items():
            self.ue_state.labels(g, "registered").set(pop.registered)
            self.ue_state.labels(g, "deregistered").set(pop.deregistered)
            self.ue_state.labels(g, "retrying").set(pop.retrying)
            self.ue_state.labels(g, "backoff").set(pop.backoff)
            self.sessions.labels(g).set(pop.sessions)
        self.success_ratio.labels("registration").set(snap.network.registration_success_ratio)
        self.success_ratio.labels("pdu_session").set(snap.network.pdu_success_ratio)
        self.throughput.set(snap.network.n3_throughput_mbps)
        self.ue_registered_ratio.set(snap.network.ue_registered_ratio)
        for m in snap.nfs.values():
            labels = (m.nf, m.nf_type, m.domain, m.vendor)
            self.nf["cpu_utilization"].labels(*labels).set(m.cpu_utilization)
            self.nf["latency_ms"].labels(*labels).set(m.latency_ms)
            self.nf["drop_ratio"].labels(*labels).set(m.drop_ratio)
            self.nf["replicas"].labels(*labels).set(m.replicas)
            info = (*labels, m.version)
            old = self._versions.get(m.nf)
            if old != info:
                if old is not None:
                    self.nf_version.remove(*old)
                self.nf_version.labels(*info).set(1)
                self._versions[m.nf] = info
            self.nf["offered_rate"].labels(*labels).set(m.offered)
            self.nf["capacity"].labels(*labels).set(m.capacity)
            if m.dropped > 0:
                self.dropped.labels(m.nf).inc(m.dropped * sim.tick_s)
        for lm in snap.links.values():
            link_labels = (lm.link, lm.interface, lm.gnb)
            self.link["messages_rate"].labels(*link_labels).set(lm.messages)
            self.link["throughput_mbps"].labels(*link_labels).set(lm.throughput_mbps)
            seen = self._ng_seen.get(lm.link, 0)
            if lm.ng_resets_total > seen:
                self.ng_resets.labels(lm.link, lm.gnb).inc(lm.ng_resets_total - seen)
            self._ng_seen[lm.link] = lm.ng_resets_total
        for proc, n in result.attempts.items():
            if n > 0:
                self.attempts.labels(proc).inc(n)
        for proc, n in result.successes.items():
            if n > 0:
                self.successes.labels(proc).inc(n)
        for (proc, element, cause), n in result.failures.items():
            if n > 0:
                self.failures.labels(proc, element, cause).inc(n)

    def set_alarms(self, active: list[Alarm]) -> None:
        tally = Tally(a.severity for a in active)
        for sev in AlarmSeverity:
            self.alarms.labels(sev.value).set(tally.get(sev, 0))
