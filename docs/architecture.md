# Architecture

## Problem setting

A 5G network is operated by several agents, one per domain and typically one
per vendor: RAN, Transport, Core (AMF/SMF/NRF/UPF, including their Kubernetes
pods) and Subscriber data (AUSF/UDM/UDR). An operator-side Incident
Coordinator sees network-wide tier-1 data and must find the root cause of a
fault that propagates across domains.

- **Partial observability.** Detailed (tier-2) evidence of a domain is
  available only to the agent that owns it; others must ask for it.
- **Asking and fixing are interventions.** A probe (trace, packet capture)
  adds load to the function it targets; a fix (restart, rollback) can destroy
  evidence and trigger cross-domain side effects such as registration storms.
- **Self-interest.** Agents may be cooperative or strategic: a strategic agent
  maximises `-MTTR - penalty * P(blamed)` and may shade answers or prefer
  fixes that erase evidence against it. Domain agents are BDI agents
  (ADR-0011) whose model of consequences is learned: impact per primitive
  action and situation (ADR-0012), blame and sanctions per situation, with
  exploration in the learning mode (ADR-0013).
- **LLM agents.** An agent of type `llm` lets a language model take its
  decisions (answer, act, fix, propose, review) from its learned estimates,
  its company's preferences and the norms in force; it may compose new fix
  plans from primitive actions; invalid answers fall back to the utility
  policy (ADR-0014).
- **Variation.** Under the `variation` mode a seed also varies fault
  severity, action outcomes (e.g. whether a rollback causes a storm), tier-2
  measurement noise and the strategic agents' parameters (ADR-0012).
- **Institutions.** Norms N1-N3 (preserve evidence before fixing, verifiable
  answers, adverse inference) are monitored by a norm monitor.

## Observability tiers

| Tier | Content | Who sees it | Cost |
|---|---|---|---|
| 1, always collected | KPI/PM counters, alarms, normal logs | Coordinator (whole network) | none |
| 2, on demand | Debug logs, per-UE/per-request traces, packet captures, in-memory state, previous versions/configs | Owning domain agent only | load on the target NF, delay; lost after restart/rollback |

## Services

| Service | Responsibility | Interfaces |
|---|---|---|
| `netsim` | NF-level simulation, procedures, UE population, faults, actions, evidence lifecycle | REST API, bus events, OTLP |
| `agent-domain` | Domain agent, BDI (ADR-0011): beliefs, goals, plan library, intentions; one image, one instance per domain | bus (ACL messages), netsim tier-2 API |
| `agent-coordinator` | Bayesian belief, value-of-information query selection, trust, fix approval, RCA report | bus, netsim tier-1 API |
| `norm-monitor` | Commitments, evidence hashes, norm checks, sanctions | bus |
| `llm-gateway` | LLM access, prompt templates, cache, replay | internal HTTP |
| `game-master` | Sessions, modes, human take-over, recording and replay (ADR-0010) | REST, bus |
| `dashboard` | NiceGUI user interface: live view, player, replay | REST to game-master |

## Message bus

Redis Streams in deployment, an in-process implementation for development;
both behind one interface (`mvrca_common.bus`, v0.2.0).

| Stream | Content |
|---|---|
| `mas.acl` | Agent communication messages (FIPA-style performatives) |
| `sim.events` | Tier-1 observable events: KPI summaries, alarms, actions, probes and snapshots (hashes only), evidence destruction |
| `sim.truth` | Ground truth: fault injections and clearings, scenario starts (game master, recorder) |
| `norm.events` | Commitments, violations, sanctions |
| `game.control` | Reserved; session control is REST (game master), player decisions use protocol `game` on `mas.acl` |

## Interaction protocols

- **P1 Diagnosis:** `QUERY-REF` / `REQUEST` -> `INFORM` | `REFUSE`.
- **P2 Remediation (Contract-Net style):** `PROPOSE` -> `OBJECT` -> `ACCEPT-PROPOSAL` | `REJECT-PROPOSAL`.
- **P3 Evidence commitment:** `COMMIT(snapshot_id, hash)` before a fix.
- **Game (human take-over):** `REQUEST decision-request` -> `INFORM decision` | `decision-expired`.

Message contents: [protocols.md](protocols.md).
