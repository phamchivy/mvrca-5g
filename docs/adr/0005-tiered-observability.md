# ADR-0005: Tiered observability (tier 1 for the operator, tier 2 per domain)

- Status: accepted
- Date: 2026-11-30

## Context

The demo is about diagnosing a multi-vendor network when the agents that
hold the decisive evidence are also suspects. If the operator's view already
contains every internal metric, the diagnosis is trivial and the scenarios
(S2 in particular) lose their point. In real networks the operator's central
management (OSS) collects KPIs, alarms and logs from every vendor, while
internals (heap usage, worker pools, routing tables, packet captures) stay
with the vendor that runs the element.

## Decision

**Tier 1** (always collected, central; `/v1/tier1/*`, Prometheus, Loki,
Jaeger, `sim.events`):

- service KPIs: registration/PDU success, attempts, UEs per NAS state,
  registered share of the subscriber base;
- per NF: offered load, dimensioned capacity, CPU, drops, response time as
  seen by callers (including the time spent waiting on downstream NFs),
  replicas, software version;
- per link, as seen from its endpoints: message rate, N3 throughput, NG
  association resets. No loss, latency or retransmission counters;
- failure counters by observing element and cause, alarms, NF logs and
  sampled traces. Transport is not instrumented: N2 failures are reported
  by the gNB.

**Tier 2** (owning domain only, on demand, from v0.5.0): NF memory and
queues, internal processing time vs downstream wait, worker-pool use,
version/config history, debug logs; transport loss, retransmissions, route
history, captures.

**Ground truth** (faults, scenarios): `/v1/faults*`, `/v1/scenarios*` and
the `sim.truth` stream, for the game master and the recorder only.

Model features that make tier 1 ambiguous in the way real incidents are:

- synchronous NFs have a worker pool; a slow dependency makes the caller
  drop requests with low CPU, and its response time grows (F3 looks like an
  AMF/SMF fault);
- SCTP retransmission with exponential back-off on N2, NG association resets
  both from transport loss and from an overloaded AMF (F2 and F1 share
  symptoms);
- SBI callers retry failed requests (load amplification).

## Consequences

- `NfMetrics` loses `queue_depth` and `memory_mb`; `LinkMetrics` loses
  latency, loss and retransmissions and gains `ng_resets_*` (breaking change
  of `mvrca-common` 0.4.0; no consumer existed yet).
- Prometheus no longer exports memory, queue, link loss or retransmission
  series; Grafana shows only tier 1.
- Agents must use tier-2 probes (with load cost) to discriminate between
  hypotheses, which is what the value-of-information query selection is for.
