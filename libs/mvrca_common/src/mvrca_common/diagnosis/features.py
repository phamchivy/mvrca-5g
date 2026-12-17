"""Binary observable features.

Tier-1 features are computed by the coordinator from what the operator's
OSS sees (a window of KPI snapshots and the alarms). Tier-2 features are
computed by the owning domain agent from a tier-2 evidence item. The same
functions are used by the calibration tool, so likelihoods and live
observations mean the same thing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from mvrca_common.schemas import KpiSnapshot

SBI_NFS = ("udm", "smf", "ausf", "pcf")

TIER1_FEATURES: dict[str, str] = {
    "t1_amf_overloaded": "AMF CPU at or above 90 %",
    "t1_amf_drops_low_cpu": "AMF drops requests while its CPU is below 80 %",
    "t1_sbi_drops": "UDM, SMF, AUSF or PCF drop requests",
    "t1_udr_slow": "UDR response time above 500 ms",
    "t1_ng_resets": "NG association resets on N2",
    "t1_amf_version_changed": "AMF software version changed recently",
}


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def tier1_features(
    window: Sequence[KpiSnapshot], baseline_versions: dict[str, str] | None = None
) -> dict[str, bool]:
    """Features over a window of tier-1 snapshots (e.g. the last 30 s)."""
    if not window:
        return {}

    def nf(name: str, attr: str) -> list[float]:
        return [float(getattr(s.nfs[name], attr)) for s in window if name in s.nfs]

    amf_cpu = _mean(nf("amf", "cpu_utilization"))
    amf_drop = _mean(nf("amf", "drop_ratio"))
    last = window[-1]
    amf_version = last.nfs["amf"].version if "amf" in last.nfs else ""
    base = (baseline_versions or {}).get("amf", amf_version)
    return {
        "t1_amf_overloaded": amf_cpu >= 0.9,
        "t1_amf_drops_low_cpu": amf_drop >= 0.1 and amf_cpu < 0.8,
        "t1_sbi_drops": any(_mean(nf(n, "drop_ratio")) >= 0.05 for n in SBI_NFS),
        "t1_udr_slow": _mean(nf("udr", "latency_ms")) >= 500,
        "t1_ng_resets": any(lk.ng_resets_recent > 0 for s in window for lk in s.links.values()),
        "t1_amf_version_changed": amf_version != base,
    }


# ---------------------------------------------------------------- tier 2
Extractor = Callable[[dict[str, Any], float], bool]  # (evidence data, now) -> value


def _spans_max(data: dict[str, Any], key: str) -> float:
    return max((float(s.get(key, 0.0)) for s in data.get("spans", [])), default=0.0)


def _max_wait(data: dict[str, Any]) -> float:
    waits = [w for s in data.get("spans", []) for w in s.get("waiting_on_ms", {}).values()]
    return max((float(w) for w in waits), default=0.0)


def _buckets_max(data: dict[str, Any], key: str) -> float:
    return max((float(b.get(key, 0.0)) for b in data.get("buckets", [])), default=0.0)


def _route_changed(data: dict[str, Any], now: float) -> bool:
    return any(
        h.get("key") == "route" and h.get("change") != "initial" and now - h.get("t", 0) <= 1800
        for h in data.get("history", [])
    )


TIER2_FEATURES: dict[str, tuple[str, Extractor]] = {
    "amf_heap_growth": (
        "AMF heap grows faster than 100 MB/min",
        lambda d, now: float(d.get("heap_growth_mb_per_min", 0.0)) > 100,
    ),
    "amf_processing_slow": (
        "AMF own processing time above 50 ms",
        lambda d, now: _spans_max(d, "processing_ms") > 50,
    ),
    "amf_waits_dependency": (
        "AMF waits more than 500 ms on a dependency",
        lambda d, now: _max_wait(d) > 500,
    ),
    "n2_loss": (
        "Packet loss above 10 % on the N2 link",
        lambda d, now: _buckets_max(d, "loss_ratio") > 0.1,
    ),
    "n2_route_changed": (
        "Route of the N2 link changed in the last 30 min",
        _route_changed,
    ),
    "udr_slow_queries": (
        "UDR query processing above 500 ms",
        lambda d, now: _buckets_max(d, "processing_ms") > 500,
    ),
    "udm_waiting": (
        "UDM waits more than 500 ms on UDR",
        lambda d, now: _max_wait(d) > 500,
    ),
    "nf_processing_slow": (
        "NF own processing time above 50 ms (counters)",
        lambda d, now: _buckets_max(d, "processing_ms") > 50,
    ),
    "gnb_sctp_retx": (
        "gNB logs SCTP retransmissions towards the AMF",
        lambda d, now: any("sctp:" in line for line in d.get("lines", [])),
    ),
}


def extract(feature: str, data: dict[str, Any], now: float) -> bool:
    if feature not in TIER2_FEATURES:
        raise KeyError(f"unknown tier-2 feature {feature}")
    return bool(TIER2_FEATURES[feature][1](data, now))
