# ADR-0011: Domain agents as explicit BDI agents

- Status: accepted
- Date: 2026-12-08

## Context

Up to v1.0 the domain agent was "BDI-style": its state (owned elements,
evidence read, snapshots, what it had fixed, rejected options) was a set of
fields of the agent class, fix options were a list per fault, and the
handlers of each message type chose and executed an option directly. The
deliberation was a utility (ADR-0009), but goals, plans and intentions were
implicit. A reader from the agent community could fairly call it a utility
maximiser with BDI labels.

## Decision

The agent keeps its behaviour and is restructured around explicit BDI
elements (`services/agent-domain/src/agent_domain/bdi.py`):

- **Beliefs** (`Beliefs`): owned elements, own faults, the institution in
  force (norms, remediation mode), tier-2 evidence read, snapshots, faults
  fixed, plans rejected per incident, faults suspected by private
  monitoring. Percepts update them; a new run resets them.
- **Desires**: the standing objectives of the policy (`Policy.desires`):
  cooperative "restore service, harm no other domain, protect own domain,
  keep the evidence, tell the truth"; strategic "restore service fast,
  avoid blame and sanctions, protect own domain".
- **Goals** (`Goal`): achievement goals posted by events: `answer(question)`
  (P1 query), `fix(fault)` (private check, request, call for proposals) and
  `review(proposal)` (P2 proposal of another domain).
- **Plan library**: `plans:` in `config/<domain>.yaml` (`fixes:` is still
  read). A plan has a trigger (the fault it is listed under), a context
  condition (`PlanContext`: norms that must or must not be in force,
  remediation mode), a body (steps) and the agent's estimate of its impact.
  Answering and reviewing use built-in communicative plans (truth, lie,
  lie-with-evidence, refuse; object, accept).
- **Intentions** (`Intention`): the plan the agent committed to for a goal,
  its stage (adopted, proposed, executing) and how it ended (achieved,
  failed, dropped). Under P2 a rejected proposal **drops the intention**, the
  plan is believed unacceptable for that incident and the goal is
  deliberated again without it (reconsideration).

The cycle: percept -> beliefs -> goal -> applicable plans (context holds,
not rejected, fault not already fixed) -> choice by the policy (utility) or
the player -> intention -> execution of the body -> status. The policy is
the deliberation function only (`rank_plans`).

`DomainAgent.mental_state()` returns beliefs, desires and intentions; the
episode harness returns it per agent (`result["agents"]`) and decision
requests to the game master carry the goal and the desires (shown on the
player's card).

## Consequences

- Behaviour is unchanged: the message sequences of all eight batch cells
  (two agent types x four regimes, seed 301) and the batch table over ten
  seeds are identical to v1.0.0.
- New plans and context conditions need configuration only; a plan that is
  not applicable under some norms is excluded before deliberation, not
  penalised in the utility.
- The plan library is the natural place for learned impact estimates and
  for plans proposed by an LLM (v1.2, v1.3): both change how plans are
  ranked or which plans exist, not the cycle.
- The agent is not a full BDI interpreter (no subgoals within plan bodies,
  no plan failure recovery by an alternative plan: a failed step ends the
  intention as failed and is reported, because under P2 only the accepted
  plan may be executed).
