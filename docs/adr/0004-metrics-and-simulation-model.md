# ADR-0004: Prometheus metrics from netsim and a fluid NF-level simulation model

- Status: accepted
- Date: 2026-11-30

## Context

The simulator must produce realistic tier-1 data (KPIs, alarms, logs,
traces) for ~100k UEs on a laptop or a small server, deterministically, so
that demo runs can be repeated. Metric names must be stable for Grafana and
for the agents.

## Decision

- **Model.** Time-stepped (1 s ticks), NF-level fluid queues: each NF has a
  capacity, a backlog bounded by its request timeout and a drop ratio. UEs
  are counts per NAS state with timer wheels (T3511 retries with attempt
  counter, T3502 and T3346 back-off). Procedure success is the product of
  the success ratios along its path, and a procedure also fails when its
  latency exceeds the UE supervision timer. Per-UE traces are sampled.
- **Metrics** are exposed by netsim itself in Prometheus format on
  `/metrics/` and scraped by Prometheus. This keeps metric names exactly
  under our control (`netsim_*`) and testable without a collector.
- **Logs and traces** go over OTLP/HTTP to the OpenTelemetry Collector; each
  simulated NF reports as its own `service.name`.
- **Determinism.** One seeded NumPy generator per simulator instance.

## Consequences

- No packet- or message-level fidelity; behaviour is faithful at the level
  of procedures, load, timers and observability, which is what the agents
  reason about.
- Per-UE identities exist only in sampled traces and logs.
- Changing a metric name is a breaking change for Grafana dashboards and
  agents and must be recorded in the CHANGELOG.
