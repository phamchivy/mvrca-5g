# ADR-0006: Evidence lifecycle, tier-2 probes and remediation actions

- Status: accepted
- Date: 2026-11-30

## Context

The demo needs three mechanisms that the agents (from v0.7.0) and the norms
(v0.8.0) build on: asking for evidence costs something, the evidence that
decides a diagnosis lives with the suspect, and fixing can destroy it
("the fix is also a cover-up"). Fixes must also have realistic side
effects across layers.

## Decision

**Internal history.** Every element records its internals each tick
(retention 30 min): load, queue, workers, drops, processing time, waits on
each dependency, heap; for links loss, retransmissions, latency, NG resets.
Version and configuration history (with change references) are persistent.

**Probes** (`configs/probes/default.yaml`, `POST /v1/tier2/{domain}/probe`):
a domain (``X-Domain-Token``) probes an element it owns; the result is an
`EvidenceItem` with a SHA-256 content hash, stored in the evidence register.
Each probe loads the element for a while (e.g. debug logging: capacity x0.85
for 120 s), which matters during an overload.

**Snapshots** (`POST /v1/tier2/{domain}/snapshot`): every applicable kind
over the whole retained history at once; copies survive later restarts.

**Destruction.** A restart or rollback of an NF (or a gNB restart) wipes its
in-memory history (counters, heap, debug logs, traces). The action records
an `EvidenceDestroyed` (element, kinds, lost time range, action id) and
notes a snapshot taken shortly before (`preserved_by`). Failover and route
revert destroy nothing. Destruction events are tier 1 (operators see that
an element was restarted); the content is not.

**Actions** (`configs/actions/default.yaml`, `POST /v1/actions/{domain}/{action}`),
handlers registered by name:

| Action | Fixes | Side effects |
|---|---|---|
| rollback | F1 (version) | wipes state; rolling restart; AMF: UE context loss -> F6 storm |
| restart | (leak, temporarily) | wipes state; AMF: F6 |
| scale_out | relieves F1 | effective after 90 s; keeps evidence |
| overload_control | relieves AMF | cause #22 rejects, T3346 back-off: RAN/UE KPIs worse |
| revert_route | F2 (route) | few seconds of loss, NG reset |
| failover | F3 (DB node) | cold cache for 90 s; keeps evidence |
| restart_gnb | nothing | cell down 20 s, all its UEs re-register (F6) |

Faults are tied to their cause (version, route, DB node), so an action that
removes the cause clears the fault and is recorded as `cleared_by`; induced
faults (F6) record `caused_by`. Ground truth stays on `sim.truth`.

## Consequences

- Agents get a realistic information/cost trade-off for value-of-
  information query selection, and a strategic agent has a reason to roll
  back fast.
- Norm N1 can be checked mechanically (snapshot before a destructive fix),
  N2 by verifying answer hashes against the register, N3 from
  `EvidenceDestroyed`.
- Tokens are development credentials; deployment overrides them per domain
  (`NETSIM_TIER2__TOKENS__<DOMAIN>`).
