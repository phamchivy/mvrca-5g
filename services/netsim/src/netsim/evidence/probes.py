"""Builders of tier-2 evidence content, one per evidence kind.

Builders read the element's internal history and persistent records
(version/config history) and return plain JSON-serialisable data. Numbers
are aggregated per bucket; debug logs are generated from the same numbers
with the wording an engineer would see.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from mvrca_common.schemas import EvidenceKind
from netsim.evidence.history import InternalHistory, LinkSample, NfSample

if TYPE_CHECKING:
    from netsim.engine import Simulator


@dataclass
class ProbeInput:
    sim: Simulator
    history: InternalHistory
    element: str
    since: float  # start of the requested window (>= start of available state)
    now: float
    bucket_s: float


Builder = Callable[[ProbeInput], dict[str, Any]]
BUILDERS: dict[tuple[EvidenceKind, str], Builder] = {}  # (kind, element class)


def builder(kind: EvidenceKind, *classes: str) -> Callable[[Builder], Builder]:
    def wrap(fn: Builder) -> Builder:
        for c in classes:
            BUILDERS[(kind, c)] = fn
        return fn

    return wrap


def _r(x: float, nd: int = 1) -> float:
    return round(float(x), nd)


def _buckets(samples: Sequence[Any], bucket_s: float) -> list[list[Any]]:
    groups: dict[int, list[Any]] = {}
    for s in samples:
        groups.setdefault(int(s.t // bucket_s), []).append(s)
    return [groups[k] for k in sorted(groups)]


def gc_pause_ms(memory_mb: float, limit_mb: float) -> float:
    """Full-GC pause grows quickly once the heap is more than half full."""
    fill = memory_mb / limit_mb if limit_mb > 0 else 0.0
    if fill < 0.5:
        return 20.0
    return 20.0 + 3000.0 * ((min(fill, 1.0) - 0.5) / 0.5) ** 2


def _nf_buckets(p: ProbeInput) -> list[list[NfSample]]:
    return _buckets(p.history.nf_samples(p.element, p.since), p.bucket_s)


def _ts(t: float) -> str:
    return f"[t={t:7.0f}s]"


# ----------------------------------------------------------------- counters
@builder(EvidenceKind.COUNTERS, "nf", "gnb")
def nf_counters(p: ProbeInput) -> dict[str, Any]:
    nf = p.sim.nfs[p.element]
    rows = []
    for b in _nf_buckets(p):
        rows.append(
            {
                "t": b[-1].t,
                "offered_per_s": _r(np.mean([s.offered for s in b])),
                "served_per_s": _r(np.mean([s.served for s in b])),
                "cpu": _r(np.mean([s.cpu for s in b]), 3),
                "workers_busy": _r(np.mean([s.inflight for s in b]), 3),
                "queue_depth": _r(max(s.queue for s in b)),
                "drop_ratio": _r(np.mean([s.drop_ratio for s in b]), 3),
                "error_ratio": _r(np.mean([s.error_ratio for s in b]), 3),
                "processing_ms": _r(max(s.processing_ms for s in b)),
                "response_ms": _r(max(s.latency_ms + s.downstream_ms for s in b)),
            }
        )
    return {
        "element": p.element,
        "nf_type": nf.nf_type,
        "version": nf.version,
        "replicas": nf.replicas,
        "worker_pool": nf.max_inflight,
        "config": dict(nf.config),
        "buckets": rows,
    }


@builder(EvidenceKind.COUNTERS, "link")
def link_counters(p: ProbeInput) -> dict[str, Any]:
    link = p.sim.links[p.element]
    samples = p.history.link_samples(p.element, p.since)
    rows = []
    prev_resets = samples[0].ng_resets_total if samples else 0
    for b in _buckets(samples, p.bucket_s):
        rows.append(
            {
                "t": b[-1].t,
                "messages_per_s": _r(np.mean([s.messages for s in b])),
                "loss_ratio": _r(np.mean([s.loss for s in b]), 3),
                "retransmissions_per_s": _r(np.mean([s.retransmissions for s in b])),
                "latency_ms": _r(max(s.latency_ms for s in b)),
                "ng_resets": b[-1].ng_resets_total - prev_resets,
                "route": b[-1].route,
            }
        )
        prev_resets = b[-1].ng_resets_total
    return {
        "element": p.element,
        "interface": link.interface,
        "route": link.config.get("route"),
        "buckets": rows,
    }


# ------------------------------------------------------------- memory state
@builder(EvidenceKind.MEMORY_STATE, "nf", "gnb")
def memory_state(p: ProbeInput) -> dict[str, Any]:
    nf = p.sim.nfs[p.element]
    rows = []
    for b in _nf_buckets(p):
        mem = float(np.mean([s.memory_mb for s in b]))
        rows.append(
            {
                "t": b[-1].t,
                "heap_mb": _r(mem),
                "gc_pause_ms": _r(gc_pause_ms(mem, nf.memory_limit_mb)),
            }
        )
    growth = 0.0
    if len(rows) >= 3:
        ts = np.array([r["t"] for r in rows])
        ms = np.array([r["heap_mb"] for r in rows])
        growth = float(np.polyfit(ts, ms, 1)[0]) * 60.0
    return {
        "element": p.element,
        "version": nf.version,
        "uptime_s": _r(p.now - nf.started_at, 0),
        "heap_limit_mb": nf.memory_limit_mb,
        "heap_growth_mb_per_min": _r(growth),
        "buckets": rows,
    }


# -------------------------------------------------------------------- trace
@builder(EvidenceKind.TRACE, "nf")
def internal_trace(p: ProbeInput) -> dict[str, Any]:
    rows = []
    internal_share = []
    slowest: dict[str, float] = {}
    for b in _nf_buckets(p):
        processing = float(np.mean([s.processing_ms for s in b]))
        queue = float(np.mean([s.latency_ms - s.processing_ms for s in b]))
        waits: dict[str, float] = {}
        for dep in b[-1].waits:
            waits[dep] = float(np.mean([s.waits.get(dep, 0.0) for s in b]))
            slowest[dep] = max(slowest.get(dep, 0.0), waits[dep])
        internal = processing + queue
        worst_wait = max(waits.values(), default=0.0)
        total = internal + worst_wait
        internal_share.append(internal / total if total > 0 else 1.0)
        rows.append(
            {
                "t": b[-1].t,
                "processing_ms": _r(processing),
                "queueing_ms": _r(queue),
                "waiting_on_ms": {d: _r(w) for d, w in waits.items()},
            }
        )
    return {
        "element": p.element,
        "spans": rows,
        "summary": {
            "internal_share": _r(np.mean(internal_share), 3) if internal_share else None,
            "slowest_dependency": max(slowest, key=lambda d: slowest[d]) if slowest else None,
        },
    }


# ---------------------------------------------------------------- debug log
@builder(EvidenceKind.DEBUG_LOG, "nf", "gnb")
def debug_log(p: ProbeInput) -> dict[str, Any]:
    nf = p.sim.nfs[p.element]
    lines = [
        f"{_ts(nf.started_at)} INFO  main: {nf.nf_type} build {nf.version} started",
    ]
    links = [lk for lk in p.sim.links.values() if lk.gnb == p.element and lk.interface == "N2"]
    for b in _buckets(p.history.nf_samples(p.element, p.since), p.bucket_s * 3):
        t = b[-1].t
        proc = max(s.processing_ms for s in b)
        mem = float(np.mean([s.memory_mb for s in b]))
        drops = float(np.mean([s.drop_ratio * s.offered for s in b]))
        busy = float(np.mean([s.inflight for s in b]))
        waits: dict[str, float] = {}
        for dep in b[-1].waits:
            waits[dep] = max(s.waits.get(dep, 0.0) for s in b)
        notable = False
        if nf.nf_type == "UDR" and proc > 3 * nf.base_latency_ms:
            io = min(0.95, proc / 2500.0)
            primary = b[-1].config.get("db_primary", "?")
            lines.append(
                f"{_ts(t)} WARN  db: slow query on subscription_data p95={proc:.0f} ms "
                f"on primary {primary}, io_wait {io:.0%}"
            )
            notable = True
        elif proc > 2 * nf.base_latency_ms:
            lines.append(
                f"{_ts(t)} WARN  worker: request processing p95={proc:.0f} ms "
                f"(baseline {nf.base_latency_ms:.0f} ms)"
            )
            notable = True
        pause = gc_pause_ms(mem, nf.memory_limit_mb)
        if pause > 100:
            lines.append(
                f"{_ts(t)} WARN  gc: full GC pause {pause:.0f} ms, "
                f"heap {mem:.0f}/{nf.memory_limit_mb:.0f} MB"
            )
            notable = True
        if waits and max(waits.values()) > 300:
            dep = max(waits, key=lambda d: waits[d])
            lines.append(
                f"{_ts(t)} WARN  sbi-client: waiting on {dep} p95={waits[dep]:.0f} ms, "
                f"workers {busy:.0%} busy"
            )
            notable = True
        if drops >= 1:
            reason = "no free worker" if busy > 0.95 else "request queue full"
            lines.append(f"{_ts(t)} ERROR ingress: {reason}, {drops:.0f} requests/s discarded")
            notable = True
        for lk in links:
            resets = [x for x in lk.ng_reset_times if b[0].t - 1 < x <= t]
            for x in resets:
                lines.append(
                    f"{_ts(x)} ERROR ngap: SCTP association to AMF lost (T3-rtx expired), "
                    "NG Setup re-initiated"
                )
                notable = True
            retx = [s.retransmissions for s in p.history.link_samples(lk.name, b[0].t) if s.t <= t]
            if retx and float(np.mean(retx)) >= 1:
                lines.append(
                    f"{_ts(t)} WARN  sctp: {float(np.mean(retx)):.0f} retransmissions/s "
                    "on association to AMF"
                )
                notable = True
        if not notable:
            lines.append(f"{_ts(t)} INFO  health: ok")
    return {"element": p.element, "version": nf.version, "lines": lines}


# --------------------------------------------------------- persistent records
@builder(EvidenceKind.SOFTWARE_VERSION, "nf", "gnb")
def software_version(p: ProbeInput) -> dict[str, Any]:
    nf = p.sim.nfs[p.element]
    return {
        "element": p.element,
        "current": nf.version,
        "uptime_s": _r(p.now - nf.started_at, 0),
        "history": [{"t": t, "version": v, "change": by} for t, v, by in nf.version_history],
        "restarts": list(nf.restart_times),
    }


@builder(EvidenceKind.CONFIG_HISTORY, "nf", "link")
def config_history(p: ProbeInput) -> dict[str, Any]:
    el = p.sim.nfs.get(p.element) or p.sim.links[p.element]
    return {
        "element": p.element,
        "current": dict(el.config),
        "history": [
            {"t": t, "key": k, "value": v, "change": by} for t, k, v, by in el.config_history
        ],
    }


# --------------------------------------------------------------------- pcap
@builder(EvidenceKind.PCAP, "link")
def pcap(p: ProbeInput) -> dict[str, Any]:
    link = p.sim.links[p.element]
    since = max(p.since, p.now - 60.0)
    samples: list[LinkSample] = p.history.link_samples(p.element, since)
    duration = max(len(samples) * p.sim.tick_s, p.sim.tick_s)
    msgs = sum(s.messages for s in samples) * p.sim.tick_s
    retx = sum(s.retransmissions for s in samples) * p.sim.tick_s
    loss = float(np.mean([s.loss for s in samples])) if samples else 0.0
    return {
        "element": p.element,
        "capture_s": duration,
        "sctp_data_chunks": round(msgs),
        "retransmitted_chunks": round(retx),
        "retransmitted_ratio": _r(retx / (msgs + retx), 3) if msgs + retx > 0 else 0.0,
        "chunk_loss_estimate": _r(loss, 3),
        "mean_retransmission_delay_ms": _r(link.retransmission_delay_ms(loss), 0),
        "rtt_ms": _r(2 * (link.base_latency_ms + link.extra_latency_ms), 1),
        "ng_resets_in_capture": link.ng_resets_since(since),
    }
