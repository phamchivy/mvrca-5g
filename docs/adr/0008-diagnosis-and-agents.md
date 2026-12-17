# ADR-0008: Diagnosis model, question selection and agent architecture

- Status: accepted
- Date: 2026-11-30

## Context

The coordinator must find the root cause of an incident in a multi-vendor
network where tier-1 data is ambiguous and the decisive tier-2 evidence is
held by the vendor domains, at a cost. The behaviour must be reproducible
and explainable on a dashboard; an LLM must not decide (ADR-0007).

## Decision

**Hypotheses and features.** Hypotheses are the catalogue faults F1, F2, F3
and F6. Observations are binary features: six tier-1 features computed by
the coordinator from a 30 s window of KPI snapshots and the alarms, and
eight tier-2 features each read by the owning domain from one probe
(`mvrca_common.diagnosis.features`). Whether something changed recently
(AMF version, route) depends on the change calendar, not on the fault: it is
reported as context and kept out of the model.

**Likelihoods.** `P(feature | fault)` is estimated by Monte-Carlo runs of the
simulator (`tools/calibrate.py`, 20 seeds per fault, three times after
detection, Laplace smoothing clipped to [0.02, 0.98]) and committed as
`configs/likelihood/default.json`. Agents and the calibration use the same
feature code.

**Belief.** Naive Bayes. An answer from an agent with trust `tau` uses
`tau * P(v|h) + (1 - tau)/2`. Tier-1 features use `tier1_trust = 0.7`
(OSS correlations are confounded).

**Questions (P1).** `configs/diagnosis/questions.yaml`: one probe of one
element read as one feature. Strategy `voi` asks one question at a time,
maximising expected information gain (bits) minus `lambda * cost`, where the
cost is the probe's load (configs/probes) plus a fixed part. The coordinator
stops at `stop_posterior` (0.95) but attributes a fault to a vendor only with
at least one tier-2 answer: if tier 1 already suffices, it asks the domain
that owns the leading hypothesis the question that best separates it from
the others (the agent that knows is the suspect). `broadcast` asks every
question at once; `tier1` asks nothing (baselines).

**Remediation (v0.7).** The coordinator asks the owner of the diagnosed
fault to fix it (`REQUEST`, protocol p2-remediation); the domain applies the
fix steps of its configuration. Contract-Net negotiation (P2) and norms
arrive in v0.8.0.

**Agents.** Hybrid BDI: perception (tier 1 / tier 2 via the netsim API),
beliefs (Bayesian belief; owned elements), deterministic deliberation
(policy objects: cooperative now, strategic in v0.8.0), actions (messages,
probes, fixes). The LLM only writes text. One `Agent` base class runs live
(bus subscription plus a clock) or inside the deterministic episode harness
(`tools/episode.py`). Since v1.1.0 the domain agents make beliefs, desires,
goals, the plan library and intentions explicit (ADR-0011).

## Consequences

- S1, S2a and S2b are diagnosed correctly with one question each; broadcast
  asks seven at about seven times the cost and slows recovery in S2a (probe
  load on an overloaded AMF); tier-1-only is right but at posterior 0.74-0.77.
- Re-running `make calibrate` after changing the simulator keeps the model
  consistent with it.
- A strategic agent (v0.8.0) can lie or refuse precisely where the
  confirmation question goes, which is what the norms address.
