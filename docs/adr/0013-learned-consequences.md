# ADR-0013: Consequences learned per primitive, situation and institution

- Status: accepted
- Date: 2026-12-10

## Context

v1.2 learned two numbers per plan, recovery time and the probability of a
side effect (ADR-0012). Three things remained a problem:

- **Unfair comparison.** Recovery time was measured from the execution to
  the service's recovery. A plan executed early (by private monitoring,
  before any service impact) scored about 0 s whatever it was; the same plan
  executed after an incident scored its real recovery time. The strategic
  core switched to the scale-out partly because of this.
- **No exploration.** An agent learned only about the plan it preferred;
  once it switched, the other plans' estimates were frozen (8 of 8 storms
  for snapshot-and-rollback against a true 0.75).
- **The decisive terms stayed hand-written.** The strategic utility is
  dominated by blame (`blame_if_*`) and sanctions, the decision to lie by
  how much a lie reduces blame. These were constants, so learning could
  only re-rank plans by recovery time.

Also, a plan the library does not contain (one an LLM composes, v1.3)
would have no experience at all.

## Decision

1. **Per primitive.** Experience is kept per fault and primitive action on
   its targets (`rollback:amf`, `scale_out:amf`, ...). Side effects are
   counted per step (the action records attribute induced faults to the
   step); recovery time is credited to the plan's effective step (its last
   step that is not a snapshot). A plan is estimated from its steps:
   `p_induce = 1 - prod(1 - p_step)`, recovery time of the effective step.
   snapshot-and-rollback and rollback now share what is learned about the
   rollback.
2. **Per situation.** Recovery times are kept separately for a service that
   was `healthy` or already `degraded` when the action was executed; the
   agent reads tier 1 when it deliberates and compares plans within the
   current situation. Side effects are pooled.
3. **Institutional consequences.** Each run the agent records what it did
   (effective action, evidence destroyed without a snapshot, lied or not,
   norms in force) and the verdict: blamed when the coordinator's
   diagnosis (broadcast) names its own fault, not blamed when nobody does
   within the window after its own fix; sanctions from the norm monitor's
   broadcasts. P(blamed) and expected sanctions per situation combine the
   prior (`blame_if_evidence`, `blame_if_destroyed`, `blame_if_destroyed_n3`,
   `blame_if_lie`, `sanction_penalty`) with the verdicts. The strategic
   utility of a plan and the gain of a lie use these estimates.
4. **Exploration.** In the learning mode (`modes.learning`, set by
   `run_batch.py --learn`) the agent picks another applicable plan with
   probability `epsilon * d / (d + n)` (0.3, d = 10, n = fixes observed for
   the fault), seeded by the run and the agent. Outside the learning mode it
   never explores, so a demo run is not random.

What stays configuration: the primitive actions (the network's API), the
plan library, the priors and the vendor's preferences (`blame_penalty`,
`honesty_cost`, sampled per run under the variation mode). The model of
consequences, what an action and an answer lead to, is learned.

## Consequences

- Without carried experience the estimates are the priors and the
  behaviour is that of 1.2.1 (identical batches).
- The learned P(blamed) can show what the vendor actually experiences:
  e.g. no blame after destroying evidence without N3, no blame for a fix
  nobody saw, blame for a storm that exposed it.
- The experience file format changed (`format: 2`); files of 1.2 are
  ignored with a warning.
- Still not learned: which domains a side effect harms, the coordinator's
  model; exploration covers plans, not answers (an agent that never lies
  under N2 keeps the prior about lying there).
