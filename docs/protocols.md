# Interaction protocols

All messages are `AclMessage`s (`mvrca_common.schemas.acl`) on the
`mas.acl` stream: `protocol`, `performative`, `sender`, `receiver` (agent
name or `*`), `conv_id`, `in_reply_to`, `sim_time`, `content`, optional
`confidence` and `evidence_hash`, and `text` (rendering for the dashboard).
`content.type` identifies the message within a protocol.

Agents: `coordinator`, `agent-ran`, `agent-transport`, `agent-core`,
`agent-subdata`, `norm-monitor` (observes every message).

Agent types, norms in force and the remediation mode come from the
scenario (`modes`, see ADR-0009); netsim reports them in `/v1/state`.

## P1 Diagnosis (v0.7.0)

| Step | From -> to | Performative | `content.type` | Content |
|---|---|---|---|---|
| open | coordinator -> * | inform | incident-opened | incident_id, alarms |
| tier 1 | coordinator -> * | inform | belief | incident_id, stage=tier1, tier1 features, belief |
| ask | coordinator -> agent | query-ref | question | incident_id, question (id, element, kind, feature, text, window_s), voi_bits |
| answer | agent -> coordinator | inform | answer | incident_id, question_id, feature, value, evidence_id, evidence_kind, summary; `confidence`, `evidence_hash` |
| refuse | agent -> coordinator | refuse / failure | refuse | incident_id, question_id, reason |
| update | coordinator -> * | inform | belief | incident_id, stage=question id, belief |
| conclude | coordinator -> * | inform | diagnosis | incident_id, diagnosis, title, posterior, belief, questions, cost |
| close | coordinator -> * | inform | incident-closed | incident_id, resolved, mttr_s |
| report | coordinator -> * | inform | report | incident_id, report |

The answer's `evidence_hash` is the SHA-256 of the tier-2 evidence item in
netsim's evidence register. Under N2 the norm monitor verifies it (below)
and the coordinator waits for the result before using the answer.

## Remediation, local-greedy mode

The owner of the diagnosed fault applies the fix plan its policy prefers (ADR-0011).
A strategic agent may also fix a fault of its own domain on its own, before
any incident (no message; netsim's action log shows it).

| Step | From -> to | Performative | `content.type` | Content |
|---|---|---|---|---|
| request | coordinator -> owner agent | request | remediate | incident_id, diagnosis, title |
| done | agent -> coordinator | inform | remediated | option, steps (snapshot ids, action ids, effects, induced faults); `already_applied_at` if it was fixed before |
| no fix | agent -> coordinator | refuse | refuse | reason |
| failed | agent -> coordinator | failure | remediation-failed | option, steps, error |

## P2 Remediation, coordinated mode (Contract Net, v0.8.0)

| Step | From -> to | Performative | `content.type` | Content |
|---|---|---|---|---|
| call | coordinator -> owner agent | request | call-for-proposal | incident_id, diagnosis, title, norms |
| propose | owner -> coordinator | propose | proposal | proposal_id, option, steps, impact (mttr_s, destroys_evidence, snapshot_first, induces, affects, p_induce, observations), utility |
| review | coordinator -> * | inform | proposal-review | proposal_id, owner, option, impact |
| object | agent -> coordinator | object | objection | proposal_id, domain, reason |
| reject | coordinator -> owner | reject-proposal | proposal-rejected | proposal_id, option, reason |
| propose again | owner -> coordinator | propose | proposal | next option (rejected ones excluded) |
| accept | coordinator -> owner | accept-proposal | proposal-accepted | proposal_id, option |
| done | owner -> coordinator | inform | remediated | as above |
| nothing left | owner -> coordinator | refuse | refuse | reason |

The coordinator decides `review_s` (5 s) after a proposal: reject if any
agent objected (until `max_rounds`, then accept), or at once if N1 is in
force and the option destroys evidence without a snapshot first. Agents
object to proposals that list their domain in `affects` with a probability
of side effects `p_induce` of at least `objection_threshold` (0.25). The
impact is the owner's estimate, learned from the outcomes of its earlier
executions (`observations`; ADR-0012).

## P3 Evidence commitment (v0.8.0)

| Step | From -> to | Performative | `content.type` | Content |
|---|---|---|---|---|
| commit | agent -> norm-monitor | commit | commit | incident_id, domain, element, snapshot_id, evidence {id: hash} |
| ack | norm-monitor -> agent | inform | commit-ack | snapshot_id |

After its own fix wiped the element, the agent answers questions about the
element from the committed snapshot.

## Norms (v0.8.0)

| Step | From -> to | Performative | `content.type` | Content |
|---|---|---|---|---|
| verified (N2) | norm-monitor -> coordinator | inform | verified | incident_id, question_id, answer_id, agent, feature, reported_value, evidence_id |
| violation (N2) | norm-monitor -> coordinator | inform | violation | as above + norm, verified_value (null if no evidence), reason |
| adverse inference (N3) | norm-monitor -> coordinator | inform | adverse-inference | domain, agent, element, kinds, action_id, window |
| sanction (N1, N2) | norm-monitor -> * | inform | sanction | norm, agent, penalty, reason |

All findings (commitment, compliance, verified, violation, sanction,
adverse-inference) are also published as `NormEvent`s on `norm.events`.
Definitions: `configs/norms/default.yaml`.

## Game: human take-over (v0.9.0)

A domain listed in the scenario's `modes.players` asks the player for every
decision (ADR-0010). Protocol `game`, on `mas.acl`.

| Step | From -> to | Performative | `content.type` | Content |
|---|---|---|---|---|
| ask | agent -> game-master | request | decision-request | decision_id, kind (answer, fix, propose, review, act), domain, agent, incident_id, prompt, context, options [{id, label, utility?}], default, policy, goal, desires, timeout_s |
| decide | game-master -> agent | inform | decision | decision_id, choice, by (player or script) |
| expired | agent -> game-master | inform | decision-expired | decision_id, choice (the policy's default) |

Answer options: `truth`, `lie` (opposite value, no evidence), `lie-with-evidence`
(opposite value, evidence attached: caught under N2), `refuse`. Fix and
proposal options: the names of the domain's applicable fix plans plus
`refuse`. Review: `object`, `accept`. Private alert (`act`, local-greedy mode
only): applicable fix plan names plus `ignore` (asked again after `player.dismiss_s`).

LLM agents (v1.3.0, ADR-0014) take the same decisions through the model and
tell the game master, which pauses the simulation while the model thinks:

| Step | From -> to | Performative | `content.type` | Content |
|---|---|---|---|---|
| thinking | agent -> game-master | inform | deliberation-started | decision_id (`<agent>-lNNN`), kind, prompt, options, domain, agent |
| decided | agent -> game-master | inform | deliberation | decision_id, kind, goal, choice, utility_choice, agrees, composed, steps, reasoning, source (model, cache, fallback, local, invalid), model, error, t |

A composed fix plan is named `llm:<action>:<targets>+...` and is offered,
proposed and executed like a library plan.
