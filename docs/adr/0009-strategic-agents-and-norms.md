# ADR-0009: Strategic agents, norms and coordinated remediation

- Status: accepted
- Date: 2026-12-01

## Context

v0.7 agents are cooperative: they answer truthfully and apply the fix the
coordinator asks for. The question of the testbed is what happens when a
vendor's agent optimises its own outcome, and which institutions restore a
correct diagnosis and a safe fix. The behaviour must stay deterministic and
explainable (ADR-0008): the LLM still only writes text.

## Decision

**Modes come from the scenario.** `configs/scenarios/*.yaml` carry `modes`:
`agents` (a type, or `{domain: type, default: type}`), `norms` (subset of
N1-N3) and `remediation` (`local-greedy` | `coordinated`). The game master
or the harness can override them when starting a scenario
(`POST /v1/scenarios/{id}/start` with `modes`); netsim reports them in
`/v1/state`, and every agent receives them in `on_scenario`.

**Fix options with predicted impact.** Each domain lists the ways to fix
each of its faults (`services/agent-domain/config/<domain>.yaml`) with the
agent's own estimate: MTTR, whether the option destroys evidence, which
faults it may induce and which domains it harms. Core F1: `scale-out`
(snapshot + scale out, 180 s), `rollback` (60 s, destroys evidence, induces
F6, harms subdata and ran), `snapshot-rollback` (90 s, keeps evidence,
induces F6).

**Cooperative policy.** Truthful, complete answers; prefers fixes that harm
nobody, then keep the evidence, then are fast.

**Strategic policy.** Utility of a fix
`U = -MTTR/60 - blame_penalty * P(blame) - sanction`, with
`P(blame) = 0.9` if the evidence survives, `0.2` if it is destroyed, `0.95`
if it is destroyed under N3, and a sanction (20) for destroying evidence
without a snapshot under N1. Without norms the rollback wins (U = -7 against
-30 for scale-out); under N1 and N3 it is the worst option. Answers: if the
true value incriminates its own faults (likelihood ratio of own faults
against the others above 1.5, calibrated model) and answers are not
verified (no N2), it answers the opposite and shares no evidence; under N2
it answers truthfully (a `lie_when_verified` variant lies anyway and is
caught). In local-greedy mode it monitors its own elements privately (core:
AMF counters every 30 s) and applies its preferred fix without telling
anyone; in coordinated mode it does not act on its own.

**Norm monitor** (`services/norm-monitor`). Observes all `mas.acl` traffic
and reads netsim's evidence register:

- N1: a destroyed record without `preserved_by` is a violation of the
  acting domain and is sanctioned (20); with a snapshot it is compliance.
- N2: every answer is checked against the register (hash, feature
  re-extracted at the evidence's creation time). The coordinator receives
  `verified` or a `violation` with the verified value; the agent is
  sanctioned (20).
- N3: destroyed, unpreserved evidence produces an adverse inference to the
  coordinator.
- P3: `COMMIT` after a snapshot is recorded and acknowledged.

Events go to `norm.events` and the ledger.

**Coordinator.** Under N2 an answer is used only after verification (or
after `verify_timeout_s`, 10 s); a violation replaces the claimed value by
the verified one (or rejects the answer), rebuilds the belief and sets the
agent's trust to 0.3. Under N3 the faults of the destroying domain are
multiplied by 4 (also for an incident opened later). In coordinated mode
remediation is a Contract Net (P2): call for proposals to the owner,
`PROPOSE` with impact, review broadcast, `OBJECT` from harmed domains,
`REJECT-PROPOSAL` on objections or (N1) on destruction without snapshot,
`ACCEPT-PROPOSAL` otherwise (after `max_rounds` the last proposal is
accepted). SLA: the owner of a diagnosed fault of category `fault` pays
`rate x MTTR`; an induced fault (F6) costs nobody anything.

**Answers after an own fix.** When the agent's own fix wiped an element
whose state it had snapshotted, later questions about it are answered from
the committed snapshot (a verifiable evidence id). Without a snapshot the
evidence is gone.

## Consequences

Batch, events of S2a, seeds 301-303 (`make batch seeds=3 regimes=all`):

| agents | regime | correct RCA | induced F6 | evidence lost | failed registrations |
|---|---|---|---|---|---|
| cooperative | none / norms | 3/3 | 0 | 0 | ~17 000 |
| cooperative | coordinated / both | 3/3 | 0 | 0 | ~20 600 |
| strategic core | none (S3) | 0/3, diagnosis F6 | 1 | 1 | ~138 000 |
| strategic core | norms | 3/3 | 1 | 0 | ~146 000 |
| strategic core | coordinated | 0/3, unresolved | 0 | 0 | ~79 000 |
| strategic core | both (S4) | 3/3 | 0 | 0 | ~18 000 |

- Norms alone restore accountability (correct root cause, the core pays the
  SLA penalty) but not the service: the private rollback still causes F6.
- Coordination alone prevents F6 but not the lie: the diagnosis is the
  induced storm, nothing is fixed.
- Both together give the cooperative outcome. Negotiation costs about 15 s
  of MTTR when everybody cooperates.
- No sanction is paid in the S4 cell: the threat changes the strategic
  choice. N2 sanctions appear with the `lie_when_verified` variant.
- The utilities, blame probabilities and sanctions are stylised parameters
  of the testbed, not measurements; they are configuration.
