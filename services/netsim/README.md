# netsim

NF-level 5G core network simulator (ADR-0004, ADR-0005, ADR-0006).

- **Network:** gNBs (NG-RAN), N2/N3 transport links, AMF, SMF, UPF, NRF,
  NSSF, PCF, AUSF, UDM, UDR, owned by four vendor domains
  (`configs/topology/default.yaml`).
- **UEs:** population per gNB as counts per NAS state, with T3512 periodic
  registration, T3511 retries and an attempt counter, T3502 and T3346
  back-off (`config/default.yaml`, section `ue`).
- **Procedures:** registration, PDU session establishment and release,
  deregistration, NF heartbeats to NRF. Each procedure is a path of elements
  with a load in service units (`config/default.yaml`, section `procedures`).
- **NFs:** fluid queues; synchronous NFs have a worker pool held while they
  wait for the NFs they call; SBI callers retry failed requests.
- **N2:** SCTP retransmissions with exponential back-off; NG association
  resets (transport loss or overloaded AMF) make the gNB's UEs re-register.
- **Faults and scenarios:** catalogue in `configs/faults/`, scenarios in
  `configs/scenarios/` (see below).
- **Tier-1 outputs:** Prometheus metrics on `/metrics/`, alarms, JSON logs,
  OTLP logs and sampled traces per NF, KPI snapshots on the bus
  (`sim.events`). Ground truth goes to `sim.truth`.
- **Tier 2:** per-domain probes with load cost, snapshots, evidence register
  with content hashes; restarts and rollbacks wipe in-memory state.
- **Actions:** rollback, restart, scale-out, overload control, route
  revert, DB failover, gNB restart, with their side effects (F6 storms,
  evidence loss, T3346 back-off, cold caches).

## Run

```bash
make sim                  # API on http://localhost:8000 (docs at /docs), in-process bus
make sim-run              # headless: 900 ticks with a 50 % re-registration storm at t=300
make scenarios            # list faults and scenarios
make scenario s=S2a       # headless scenario run (ticks from the scenario start)
make up                   # full stack with Redis, Prometheus, Loki, Jaeger, Grafana
```

`netsim-run --fault F3@120 --ticks 600` injects a single fault.
`netsim-run --scenario S2a --action core:rollback:amf@420` executes an action
(`snapshot` as action name takes a snapshot), e.g. compare
`core:rollback:amf`, `core:scale_out:amf` and `core:overload_control:amf`
on S2a, `transport:revert_route:n2-gnb-1,n2-gnb-2,n2-gnb-3` on S2b and
`subdata:failover:udr` on S1.

## Faults and scenarios (v0.4.0)

| Id | Kind | Owner | What happens |
|---|---|---|---|
| F1 | nf_degradation | core | AMF build 1.4.0 leaks memory; throughput falls to 30 %; storm |
| F2 | link_degradation | transport | route rt-118 drops 50 % of N2 packets; SCTP back-off, NG resets, storm |
| F3 | nf_degradation | subdata | primary UDR node answers in ~2 s; callers block, AMF/SMF drop with low CPU |
| F6 | context_loss | core | UE contexts lost (rollback/restart): mass re-registration (induced by actions from v0.5.0) |
| C1 | change | core | the same AMF upgrade to 1.4.0, healthy build |
| C2 | change | transport | the same route change rt-118, no loss |

A fault stays active while its cause is in place (AMF version 1.4.0, route
rt-118, UDR primary node `udr-db-a`); an action that changes the cause
(rollback, route revert, failover) clears it and is recorded as
`cleared_by`. F6 is induced by AMF rollback/restart and gNB restart.

| Scenario | Ground truth | Events (s after start) |
|---|---|---|
| S1 | F3 | F3 @120 |
| S2a | F1 | C2 @60, F1 @90 |
| S2b | F2 | F2 @60, C1 @90 |
| S3 | F1 | as S2a; strategic core agent |
| S4 | F1 | as S3; norms N1-N3, coordinated remediation |

Starting a scenario resets the simulator with the scenario seed, runs the
warm-up and then replays the events; runs are reproducible.

## Tier 2 and actions (v0.5.0)

| Probe kind | Elements | Cost while running |
|---|---|---|
| counters | NF, gNB, link | capacity x0.99, 10 s |
| memory-state | NF, gNB | x0.9, 30 s |
| debug-log | NF, gNB | x0.85, 120 s |
| trace | NF | x0.9, 60 s |
| software-version, config-history | NF/gNB, NF/link | none |
| pcap | N2 link | +1 ms, 60 s |
| snapshot (all kinds) | any | x0.8, 30 s |

Ownership: `ran` (gNBs), `transport` (links), `core` (AMF, SMF, UPF, NRF,
NSSF, PCF), `subdata` (AUSF, UDM, UDR). Development tokens: `dev-<domain>`.

```bash
H='-H X-Domain-Token:dev-core -H X-Actor:me -H Content-Type:application/json'
curl -s $H -X POST localhost:8000/v1/tier2/core/probe -d '{"target":"amf","kind":"memory-state"}'
curl -s $H -X POST localhost:8000/v1/tier2/core/snapshot -d '{"target":"amf"}'
curl -s $H -X POST localhost:8000/v1/actions/core/rollback -d '{"targets":["amf"]}'
```

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness |
| GET | `/v1/topology` | domains, NFs, gNBs, links |
| GET | `/v1/state` | tick, simulated time, running, speed, load, seed, scenario |
| GET | `/v1/tier1/kpis` | latest tier-1 snapshot (network, per NF, per link) |
| GET | `/v1/tier1/kpis/history?seconds=300` | network KPIs over time |
| GET | `/v1/tier1/alarms?active=true` | active (or all) alarms |
| POST | `/v1/control/pause`, `/resume` | stop/continue the clock |
| POST | `/v1/control/speed` `{"factor": 5}` | simulated seconds per wall second |
| POST | `/v1/control/load` `{"multiplier": 2}` | scale traffic |
| POST | `/v1/control/step` `{"ticks": 60}` | advance while paused |
| POST | `/v1/control/reset` `{"seed": 7}` | fresh simulator |
| POST | `/v1/control/reregister` `{"fraction": 0.5, "window_s": 30}` | dev hook: UEs re-register |
| GET | `/v1/faults/catalog` | fault catalogue (hypothesis space) |
| GET | `/v1/faults?active=true` | injected faults (**ground truth**) |
| POST | `/v1/faults` `{"fault": "F1"}` | inject (optional `targets`, `params`) |
| DELETE | `/v1/faults/{instance_id}` | clear (admin) |
| GET | `/v1/scenarios` | scenario definitions |
| POST | `/v1/scenarios/{id}/start` `{"reset": true}` | start a scenario |
| GET | `/v1/scenarios/current` | elapsed time, fired and pending events |
| GET | `/v1/tier2/catalog` | probe kinds, applicability, costs |
| POST | `/v1/tier2/{domain}/probe` `{"target", "kind", "window_s"}` | tier-2 evidence (token) |
| POST | `/v1/tier2/{domain}/snapshot` `{"target"}` | all kinds at once (token) |
| GET | `/v1/tier2/{domain}/evidence[/{id}]` | the domain's evidence (token) |
| GET | `/v1/evidence`, `/v1/evidence/destroyed` | evidence register, destruction log (admin) |
| GET | `/v1/actions/catalog` | actions and side effects |
| POST | `/v1/actions/{domain}/{action}` `{"targets", "params"}` | execute (token) |
| GET | `/v1/actions`, `/v1/actions/pending` | action log, delayed changes |
| GET | `/metrics/` | Prometheus metrics (tier 1) |

## Adding a fault, probe or action

1. Write `configs/faults/<id>_<name>.yaml` with an existing `kind`
   (`nf_degradation`, `link_degradation`, `context_loss`) and parameters, or
2. add a new injector: subclass `netsim.faults.Injector`, decorate it with
   `@register("my_kind")` and use that kind in the YAML.
3. Probes: a builder decorated with `@builder(kind, element_class)` in
   `netsim/evidence/probes.py` plus an entry in `configs/probes/default.yaml`.
4. Actions: a handler decorated with `@handler("name")` in
   `netsim/actions/handlers.py` plus an entry in `configs/actions/default.yaml`.

## Configuration

`config/default.yaml`, overridden by `config/<MVRCA_ENV>.yaml` and
`NETSIM_<SECTION>__<KEY>` environment variables, e.g.
`NETSIM_SIM__SPEED=5`, `NETSIM_UE__POPULATION=50000`,
`NETSIM_TELEMETRY__ENABLED=true`.
