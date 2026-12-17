"""Time-stepped NF-level simulator.

One ``step()``:

1. effect hooks of every element are reset, then the effect providers
   (faults, transient action effects) set them for this tick;
2. every synchronous NF gets the response time of the NFs it calls
   (previous tick), which bounds its worker pool;
3. every gNB's UE population produces procedure attempts (registration,
   PDU session establishment/release, deregistration), including NAS retries;
4. attempts are turned into load on the elements of each procedure path.
   Load reaching an element is reduced by the failure ratios of the elements
   before it (previous tick), and SBI/PFCP requests that failed are retried
   (``sbi_retries``), which amplifies load on a failing NF;
5. every NF and link updates its queue/loss state;
6. procedure success probability = product of element success ratios, and
   the procedure fails if its latency exceeds the UE supervision timer;
7. outcomes are sampled per UE group and the populations are updated.

Failures on a transport link are reported by the link's gNB (the observer),
as an operator would see them. The simulator performs no I/O; telemetry is
produced from ``TickResult``.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Protocol

import numpy as np

from mvrca_common.schemas import (
    KpiSnapshot,
    LinkMetrics,
    NetworkKpis,
    NfMetrics,
    TopologySpec,
)
from netsim.nf import NetworkFunction
from netsim.procedures import ResolvedStep, resolve_paths
from netsim.settings import NetsimSettings
from netsim.transport import Link
from netsim.ue import UePopulation
from netsim.ue.population import TickDemand

UE_TIMER = "ue"

CAUSE_BY_TYPE = {
    "gNB": "ngap_overload",
    "AMF": "nas_processing_timeout",
    "UPF": "pfcp_timeout",
    "N2": "ngap_sctp_retx_exhausted",
    "N3": "n3_gtpu_loss",
}
DEFAULT_CAUSE = "sbi_timeout_504"
# NFs called over SBI (or PFCP) whose callers retry failed requests.
RETRIED_TYPES = {"AUSF", "UDM", "UDR", "PCF", "NSSF", "NRF", "SMF", "UPF"}
RECENT_RESET_S = 60.0


class EffectProvider(Protocol):
    """Sets effect hooks on elements at the start of every tick."""

    def apply(self, sim: Simulator) -> None: ...


@dataclass
class ProcedureSample:
    """One sampled UE procedure, for traces and logs."""

    procedure: str
    gnb: str
    supi: str
    success: bool
    failed_element: str | None
    cause: str | None
    hops: list[tuple[str, float]]  # (element, latency ms)


@dataclass
class TickResult:
    snapshot: KpiSnapshot
    attempts: dict[str, float]
    successes: dict[str, float]
    failures: dict[tuple[str, str, str], float]  # (procedure, observer, cause) -> count
    samples: list[ProcedureSample] = field(default_factory=list)


class Simulator:
    def __init__(self, topology: TopologySpec, settings: NetsimSettings) -> None:
        self.topology = topology
        self.settings = settings
        self.tick_s = settings.sim.tick_s
        self.rng = np.random.default_rng(settings.sim.seed)
        self.tick = 0
        self.load_multiplier = 1.0
        self.effects: list[EffectProvider] = []

        self.nfs: dict[str, NetworkFunction] = {}
        for nf in topology.nfs:
            self.nfs[nf.name] = NetworkFunction(
                name=nf.name,
                nf_type=nf.nf_type,
                domain=nf.domain,
                vendor=topology.vendor_of(nf.domain),
                replicas=nf.replicas,
                capacity_per_replica=nf.capacity_per_replica,
                base_latency_ms=nf.base_latency_ms,
                timeout_ms=nf.timeout_ms,
                base_memory_mb=nf.base_memory_mb,
                version=nf.version,
                depends_on=list(nf.depends_on),
                max_inflight=nf.max_inflight,
                config=dict(nf.config),
            )
        for g in topology.gnbs:
            self.nfs[g.name] = NetworkFunction(
                name=g.name,
                nf_type="gNB",
                domain="ran",
                vendor=topology.vendor_of("ran"),
                replicas=1,
                capacity_per_replica=g.capacity,
                base_latency_ms=g.base_latency_ms,
                timeout_ms=g.timeout_ms,
            )
        self.links: dict[str, Link] = {
            link.name: Link(
                name=link.name,
                interface=link.interface,
                gnb=link.gnb,
                peer=link.peer,
                domain=link.domain,
                vendor=topology.vendor_of(link.domain),
                base_latency_ms=link.base_latency_ms,
                base_loss_ratio=link.loss_ratio,
                config=dict(link.config),
            )
            for link in topology.links
        }

        total_share = sum(g.ue_share for g in topology.gnbs)
        self.populations: dict[str, UePopulation] = {}
        for g in topology.gnbs:
            size = round(settings.ue.population * g.ue_share / total_share)
            self.populations[g.name] = UePopulation(
                g.name, size, settings.ue, self.rng, self.tick_s
            )
        self.population_size = sum(p.size for p in self.populations.values())

        self.paths: dict[tuple[str, str], list[ResolvedStep]] = resolve_paths(
            settings.procedures, topology
        )
        self.ue_timers = {p: s.ue_timer_ms for p, s in settings.procedures.items()}
        self._fail_prev: dict[str, float] = {}
        maxlen = max(1, int(settings.sim.history_s / self.tick_s))
        self.history: deque[KpiSnapshot] = deque(maxlen=maxlen)

    # ---------------------------------------------------------------- helpers
    @property
    def sim_time(self) -> float:
        return self.tick * self.tick_s

    def element_domain(self, name: str) -> str:
        return self.nfs[name].domain if name in self.nfs else self.links[name].domain

    def element_fail(self, name: str) -> float:
        if name in self.nfs:
            return self.nfs[name].fail_ratio
        return self.links[name].fail_ratio

    def element_kind(self, name: str) -> str:
        if name in self.nfs:
            return self.nfs[name].nf_type
        return self.links[name].interface

    def observer(self, element: str) -> str:
        """Element that reports failures of ``element`` (a link's gNB)."""
        if element in self.links:
            return self.links[element].gnb
        return element

    def cause_of(self, element: str) -> str:
        return CAUSE_BY_TYPE.get(self.element_kind(element), DEFAULT_CAUSE)

    def step_fail(self, step: ResolvedStep) -> float:
        """Failure probability of one procedure step (all its messages on a link)."""
        f = min(self.element_fail(step.element), 0.999999)
        if step.element in self.links:
            return 1.0 - float((1.0 - f) ** step.units)
        return f

    def step_latency(self, step: ResolvedStep) -> float:
        if step.element in self.links:
            return self.links[step.element].latency_ms * step.units
        return self.nfs[step.element].latency_ms

    # ---------------------------------------------------------------- control
    def force_reregistration(self, fraction: float, window_s: float, gnb: str | None = None) -> int:
        targets = [gnb] if gnb else list(self.populations)
        return sum(
            self.populations[g].force_reregistration(self.tick, fraction, window_s) for g in targets
        )

    def ng_reset(self, link: str, fraction: float, window_s: float) -> int:
        """NG association of a gNB is reset: UEs with ongoing procedures re-register."""
        lk = self.links[link]
        lk.record_ng_reset(self.sim_time)
        return self.force_reregistration(fraction, window_s, lk.gnb)

    # ------------------------------------------------------------------- step
    def _apply_effects(self) -> None:
        for nf in self.nfs.values():
            nf.reset_effects()
        for link in self.links.values():
            link.reset_effects()
        for provider in self.effects:
            provider.apply(self)
        for nf in self.nfs.values():
            if nf.depends_on:
                nf.downstream_ms = max(self.nfs[d].response_ms for d in nf.depends_on)

    def step(self) -> TickResult:
        self.tick += 1
        dt = self.tick_s
        self._apply_effects()
        demands: dict[str, TickDemand] = {
            g: pop.begin_tick(self.tick, self.load_multiplier)
            for g, pop in self.populations.items()
        }

        retries = self.settings.sbi_retries
        offered: dict[str, float] = defaultdict(float)
        for g, d in demands.items():
            counts = {
                "registration": d.registration.total,
                "pdu_session": d.pdu_total,
                "pdu_release": d.pdu_release,
                "deregistration": d.deregistration,
            }
            for proc, n in counts.items():
                if n <= 0 or (proc, g) not in self.paths:
                    continue
                reach = 1.0
                for step in self.paths[(proc, g)]:
                    prev = self._fail_prev.get(step.element, 0.0)
                    amplify = 1.0
                    if step.element in self.nfs and self.nfs[step.element].nf_type in RETRIED_TYPES:
                        amplify += retries * prev
                    offered[step.element] += n * step.units * reach * amplify
                    if step.element in self.links:
                        reach *= (1.0 - prev) ** step.units
                    else:
                        reach *= 1.0 - prev
                        reject = self.nfs[step.element].nas_reject_ratio
                        if proc == "registration" and reject > 0:
                            # rejected with cause #22: no further SBI work
                            reach *= 1.0 - reject
        nrf = next((nf for nf in self.nfs.values() if nf.nf_type == "NRF"), None)
        if nrf is not None:
            replicas = sum(nf.replicas for nf in self.nfs.values() if nf.nf_type != "gNB")
            offered[nrf.name] += replicas * dt / self.settings.nrf_heartbeat_s

        for nf in self.nfs.values():
            nf.update(offered.get(nf.name, 0.0), dt)
        self._overload_ng_resets()
        for link in self.links.values():
            link.update(offered.get(link.name, 0.0), dt)
            if link.interface == "N3":
                sessions = self.populations[link.gnb].sessions
                link.throughput_mbps = (
                    sessions * self.settings.ue.session_rate_kbps / 1000.0 * (1 - link.fail_ratio)
                )

        attempts: dict[str, float] = defaultdict(float)
        successes: dict[str, float] = defaultdict(float)
        failures: dict[tuple[str, str, str], float] = defaultdict(float)
        reject_ratio = max((nf.nas_reject_ratio for nf in self.nfs.values()), default=0.0)

        for g, d in demands.items():
            pop = self.populations[g]
            # registration
            p_reg, _latency, hazards = self._path_success("registration", g)
            reg_d = d.registration
            s, f, rej = pop.apply_registration(self.tick, reg_d, p_reg, reject_ratio)
            attempts["registration"] += reg_d.total
            successes["registration"] += s
            self._attribute(failures, "registration", f, hazards)
            if rej:
                failures[("registration", "amf", "nas_congestion_cause_22")] += rej
            # PDU session establishment
            p_pdu, _latency, hazards = self._path_success("pdu_session", g)
            s, f = pop.apply_pdu(self.tick, d.pdu_new, d.pdu_retry, p_pdu)
            attempts["pdu_session"] += d.pdu_total
            successes["pdu_session"] += s
            self._attribute(failures, "pdu_session", f, hazards)
            # releases and deregistrations are counted as attempts (load only)
            attempts["pdu_release"] += d.pdu_release
            successes["pdu_release"] += d.pdu_release
            attempts["deregistration"] += d.deregistration
            successes["deregistration"] += d.deregistration

        self._fail_prev = {name: self.element_fail(name) for name in [*self.nfs, *self.links]}
        snapshot = self._snapshot(attempts, successes)
        self.history.append(snapshot)
        return TickResult(
            snapshot=snapshot,
            attempts=dict(attempts),
            successes=dict(successes),
            failures=dict(failures),
            samples=self._samples(),
        )

    def _overload_ng_resets(self) -> None:
        cfg = self.settings.ng_reset_on_overload
        for name, link in self.links.items():
            peer = self.nfs.get(link.peer)
            if (
                link.interface == "N2"
                and peer is not None
                and peer.drop_ratio >= cfg.drop_threshold
                and self.rng.random() < self.tick_s / cfg.mean_interval_s
            ):
                self.ng_reset(name, cfg.fraction, cfg.window_s)

    def _path_success(self, proc: str, gnb: str) -> tuple[float, float, dict[str, float]]:
        p = 1.0
        latency = 0.0
        hazards: dict[str, float] = {}
        for step in self.paths.get((proc, gnb), []):
            f = min(self.step_fail(step), 0.999999)
            p *= 1.0 - f
            latency += self.step_latency(step)
            if f > 0:
                hazards[step.element] = hazards.get(step.element, 0.0) - math.log1p(-f)
        timer = self.ue_timers.get(proc)
        if timer is not None and latency > 0.5 * timer:
            # Per-UE latency is spread around the mean: the share of UEs whose
            # procedure exceeds the timer grows linearly from 0.5x to 1.5x the timer.
            p_late = min((latency - 0.5 * timer) / timer, 1.0)
            if p_late > 0:
                p *= 1.0 - p_late
                hazards[UE_TIMER] = -math.log1p(-min(p_late, 0.999999))
        return p, latency, hazards

    def _attribute(
        self,
        failures: dict[tuple[str, str, str], float],
        proc: str,
        count: int,
        hazards: dict[str, float],
    ) -> None:
        if count <= 0:
            return
        total = sum(hazards.values())
        if total <= 0:
            failures[(proc, "unknown", "unknown")] += count
            return
        for element, h in hazards.items():
            if element == UE_TIMER:
                key = (proc, UE_TIMER, "ue_timer_expiry")
            else:
                key = (proc, self.observer(element), self.cause_of(element))
            failures[key] += count * h / total

    # --------------------------------------------------------------- outputs
    def _snapshot(self, attempts: dict[str, float], successes: dict[str, float]) -> KpiSnapshot:
        def ratio(proc: str) -> float:
            a = attempts.get(proc, 0.0)
            return successes.get(proc, 0.0) / a if a > 0 else 1.0

        pops = self.populations.values()
        registered = sum(p.registered for p in pops)
        network = NetworkKpis(
            registration_attempts=attempts.get("registration", 0.0) / self.tick_s,
            registration_success=successes.get("registration", 0.0) / self.tick_s,
            registration_success_ratio=ratio("registration"),
            pdu_attempts=attempts.get("pdu_session", 0.0) / self.tick_s,
            pdu_success=successes.get("pdu_session", 0.0) / self.tick_s,
            pdu_success_ratio=ratio("pdu_session"),
            ue_registered=registered,
            ue_registered_ratio=registered / self.population_size if self.population_size else 0.0,
            ue_deregistered=sum(p.deregistered for p in pops),
            ue_retrying=sum(p.retrying for p in pops),
            ue_backoff=sum(p.backoff for p in pops),
            pdu_sessions_active=sum(p.sessions for p in pops),
            n3_throughput_mbps=sum(
                link.throughput_mbps for link in self.links.values() if link.interface == "N3"
            ),
        )
        nfs = {
            nf.name: NfMetrics(
                nf=nf.name,
                nf_type=nf.nf_type,
                domain=nf.domain,
                vendor=nf.vendor,
                replicas=nf.replicas,
                capacity=nf.replicas * nf.capacity_per_replica,
                offered=nf.offered_rate,
                served=nf.served_rate,
                dropped=nf.dropped / self.tick_s,
                drop_ratio=nf.drop_ratio,
                cpu_utilization=nf.cpu_utilization,
                latency_ms=nf.response_ms,
                version=nf.version,
            )
            for nf in self.nfs.values()
        }
        recent = self.sim_time - RECENT_RESET_S
        links = {
            link.name: LinkMetrics(
                link=link.name,
                interface=link.interface,
                gnb=link.gnb,
                messages=link.messages_rate,
                throughput_mbps=link.throughput_mbps,
                ng_resets_total=link.ng_resets_total,
                ng_resets_recent=link.ng_resets_since(recent),
            )
            for link in self.links.values()
        }
        return KpiSnapshot(
            sim_time=self.sim_time, tick=self.tick, network=network, nfs=nfs, links=links
        )

    def _samples(self) -> list[ProcedureSample]:
        n = self.settings.telemetry.traces_per_tick
        if n <= 0:
            return []
        gnbs = list(self.populations)
        out: list[ProcedureSample] = []
        for i in range(n):
            proc = "registration" if i % 2 == 0 else "pdu_session"
            g = gnbs[int(self.rng.integers(len(gnbs)))]
            p, _latency, hazards = self._path_success(proc, g)
            success = bool(self.rng.random() < p)
            failed = cause = None
            if not success and hazards:
                names = list(hazards)
                weights = np.array([hazards[e] for e in names])
                failed = names[int(self.rng.choice(len(names), p=weights / weights.sum()))]
                cause = "ue_timer_expiry" if failed == UE_TIMER else self.cause_of(failed)
            hops = [(s.element, self.step_latency(s)) for s in self.paths[(proc, g)]]
            supi = (
                f"imsi-{self.topology.plmn.replace('-', '')}{int(self.rng.integers(10**9, 10**10))}"
            )
            out.append(ProcedureSample(proc, g, supi, success, failed, cause, hops))
        return out
