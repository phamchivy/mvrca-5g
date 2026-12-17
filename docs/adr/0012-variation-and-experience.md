# ADR-0012: Seeded variation and impact estimates learned from experience

- Status: accepted; the learning part is refined by ADR-0013 (per primitive,
  per situation, institutional consequences, exploration)
- Date: 2026-12-08

## Context

Up to v1.1 a seed changed only the UE dynamics. Faults had fixed
parameters, a rollback always caused the re-registration storm, tier-2
readings were exact, every strategic agent had the same utility and lied
whenever nobody verified. Over ten seeds the categorical outcomes (correct
diagnosis, storm, evidence lost) were identical, so the seeds showed that
the effect was robust but not how it varies. The plans' impact estimates
(MTTR, induced faults) were configuration constants the agents never
revised.

## Decision

**Variation is a scenario mode** (`modes.variation: true`; `run_batch.py
--variation`). Without it every result of v1.1 is unchanged. With it, all
of the following are seeded by the run's seed, so a run is reproducible:

- *Fault severity*: catalogue faults sample the parameters in their `vary`
  block when injected (F1: ramp 200-280 s, capacity factor 0.22-0.38,
  latency 180-320 ms, leak 6-10 MB/s; F2 and F3 likewise).
- *Action outcomes*: actions apply their `vary` block (dotted paths into
  the handler configuration) at each execution: a rollback or restart of
  the AMF loses UE contexts and causes F6 with probability 0.75 (a
  graceful restart otherwise), the lost fraction is 0.3-0.6, restart
  durations 40-90 s, scale-out start-up 60-120 s, failover warm-up
  60-120 s.
- *Measurement noise*: tier-2 numeric readings get multiplicative
  log-normal noise (`tier2.noise_cv`, 0.1) before the evidence is hashed,
  so the norm monitor's re-extraction (N2) sees the same values.
- *Agent heterogeneity*: each strategic agent samples `blame_penalty`
  (15-45) and `honesty_cost` (0-25) per run (`strategic.vary`), seeded by
  the run's seed and its name.

netsim's variation has its own random stream, so the UE dynamics of a seed
do not depend on how many values are drawn.

**Lying is a utility decision.** Without N2 a strategic agent lies about
an incriminating reading only when it pays:
`blame_penalty * (blame_if_evidence - blame_if_lie) - honesty_cost > 0`
(defaults 30 * (0.9 - 0.3) - 0 = 18: it lies, as before). Under N2 it does
not lie (unless `lie_when_verified`).

**Impact estimates are learned** (`agent_domain.experience`). After
executing a plan the agent observes, for `window_s` (480 s), the network's
registration success ratio (tier 1) and its own action records: the
recovery time is the last time the ratio was below 0.95, and the plan
induced a fault or not. A plan's estimate combines the configured value
(counting as `prior_weight` = 3 observations) with the observations:
`p_induce = (w p0 + k) / (w + n)`, `mttr = (w m0 + sum t) / (w + n)`.
Plans carry `p_induce` (probability of their side effects) and the number
of observations; proposals (P2) state them, and a domain objects when the
probability of harm to it is at least `objection_threshold` (0.25). The
cooperative policy ranks plans by expected harm, then evidence, then MTTR.

Experience outlives runs: a live agent keeps it in memory or in a file
(`experience.path`); the harness passes it from episode to episode
(`EpisodeConfig.experience`; `run_batch.py --learn` runs the seeds in
order, every regime of a seed in turn, with one experience per agent
preset, and writes `learning.csv`).

The batch summary gives 95 % intervals: Wilson for rates, a seeded
percentile bootstrap for means (Student t up to 1.2.2, which gave negative
bounds for counts that are mostly 0).

## Consequences

- Results now show how outcomes vary: under variation a strategic vendor
  without institutions sometimes rolls back without a storm (nobody ever
  notices the fault), lies in only part of the runs, and the coordinator
  is right in a share of runs rather than always or never.
- With learning, the strategic vendor's estimates move towards the
  simulator's real outcomes; under norms alone it stops preferring
  snapshot-and-rollback once experience shows that the storm it causes
  makes recovery slower than a scale-out (see `docs/results.md`).
- Exploration is not modelled: an agent learns only about plans it
  executes. Here the core learns the scale-out's real recovery time from
  incidents where negotiation forced it.
- Harmed domains are not learned: when a plan induces a fault, its
  configured `affects` are taken as harmed.
- Not covered by variation: the coordinator's likelihood model, the
  cooperative agents, the scenario's event times.
