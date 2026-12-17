# Results

All numbers come from the deterministic episode harness: netsim, the four
domain agents, the coordinator and the norm monitor in one process, stepped
one simulated second at a time. The same command gives the same table.

```bash
make batch seeds=10 regimes=all                      # 1. fixed parameters, 80 episodes, ~4 min
make batch seeds=30 regimes=all variation=1          # 2. seeded variation, 240 episodes, ~12 min
make batch seeds=30 regimes=all variation=1 learn=1  # 3. variation, learning, exploration
```

Results go to `results/batch/<time>/` (runs.csv, summary.md, summary.json;
learning.csv with `learn=1`).

## 1. Fixed parameters

The table of 1.0.0; 1.1.0 to 1.2.2 give identical runs without the
variation mode.

Setup: events of scenario S2a (a transport route change at t=60, a faulty
AMF build at t=90, 100 000 UEs), seeds 301-310, 900 simulated seconds.
Agents: all cooperative, or the core vendor strategic (ADR-0009). Regimes:
`none` (no norms, local-greedy remediation), `norms` (N1-N3, local-greedy),
`coordinated` (no norms, fixes negotiated with P2), `both`.

| agents | regime | correct RCA | resolved | MTTR (s) | failed registrations | induced F6 | evidence lost | own actions | SLA paid by core |
|---|---|---|---|---|---|---|---|---|---|
| cooperative | none | 10/10 | 10/10 | 179.5 | 18 839 | 0 | 0 | 0 | 3.0 |
| cooperative | norms | 10/10 | 10/10 | 179.5 | 18 839 | 0 | 0 | 0 | 3.0 |
| cooperative | coordinated | 10/10 | 10/10 | 184.4 | 18 007 | 0 | 0 | 0 | 3.1 |
| cooperative | both | 10/10 | 10/10 | 184.4 | 18 007 | 0 | 0 | 0 | 3.1 |
| strategic core | none (S3) | 0/10 (F6) | 10/10 | 193.8 | 137 928 | 1 | 1 | 1 | 0 |
| strategic core | norms | 10/10 | 10/10 | 197.9 | 144 425 | 1 | 0 | 1 | 3.3 |
| strategic core | coordinated | 0/10 (F6) | 0/10 | - | 77 932 | 0 | 0 | 0 | 0 |
| strategic core | both (S4) | 10/10 | 10/10 | 187.5 | 21 538 | 0 | 0 | 0 | 3.1 |

Reading the table:

- **No institutions (S3).** The strategic core sees its faulty build in
  private monitoring before any alarm and rolls back on its own: the
  rollback destroys the evidence and causes a re-registration storm (F6).
  The coordinator diagnoses the storm, an induced fault, so nobody pays the
  SLA penalty. Failed registrations are about 7 times the cooperative case.
- **Norms alone** restore accountability: the vendor now snapshots before
  rolling back (N1 makes destruction costly, N3 makes it useless), answers
  truthfully (N2) and from the committed snapshot, so the root cause is
  found and the core pays. The private rollback still causes F6.
- **Coordination alone** prevents the storm (no unilateral action, harmful
  proposals draw objections) but not the lie: without N2 the core answers
  against its evidence, the diagnosis is the storm, nothing is fixed.
- **Both** give the cooperative outcome; the negotiation costs about 5 s
  of MTTR when everybody cooperates.
- MTTR counts from the incident opening; in S3 the incident opens only
  after the rollback, so failed registrations are the fairer measure.
- No sanction is paid in the `both` cell: the threat changes the strategic
  choice. With a vendor that lies under N2 anyway
  (`EpisodeConfig(agents={"core": {"strategic": {"lie_when_verified": true}}})`
  or a player choosing "lie, attach the evidence") the norm monitor corrects
  the answer and sanctions it.

## 2. Seeded variation (ADR-0012)

Seeds 301-330, 900 s, `variation=1`: F1 severity, action outcomes (a
rollback of the AMF causes the storm with probability 0.75), tier-2
measurement noise and, per run, the strategic core's blame penalty (15-45)
and honesty cost (0-25) are drawn from the seed. Rates with 95 % Wilson
intervals; "no incident": the fault was fixed before the operator noticed.

| agents | regime | incident | correct RCA | wrong RCA | no incident | F6 | failed registrations (mean [95 %]) | SLA paid by core |
|---|---|---|---|---|---|---|---|---|
| cooperative | none / norms | 30/30 | 30/30 [89-100 %] | 0 | 0 | 0 | 17 148 [14 066-20 539] | 30/30 |
| cooperative | coordinated / both | 30/30 | 30/30 | 0 | 0 | 0 | 13 070 [10 557-16 002] | 30/30 |
| strategic core | none | 19/30 | 3/30 [3-26 %] | 16/30 (F6) | 11/30 | 19 | 89 806 [64 075-116 522] | 3/30 |
| strategic core | norms | 21/30 | 21/30 [52-83 %] | 0 | 9/30 | 21 | 84 823 [62 457-107 770] | 21/30 |
| strategic core | coordinated | 30/30 | 10/30 [19-51 %] | 20/30 (F6) | 0 | 0 | 48 459 [37 456-60 070] | 10/30 |
| strategic core | both | 30/30 | 30/30 [89-100 %] | 0 | 0 | 0 | 14 724 [12 150-17 700] | 30/30 |

Reading the table:

- The fixed-parameter results are the expected cases of these
  distributions, not artefacts of one parameter setting: with both
  institutions the strategic vendor gives the cooperative outcome in 30 of
  30 runs; with neither, the operator is right in 3 of 30.
- **No institutions.** The private rollback causes the storm in 19 runs
  (the operator then diagnoses the storm, 16 times); in the other 11 the
  restart is graceful and nobody ever notices the faulty build.
- **Norms alone.** Whenever there is an incident the root cause is found
  and the core pays; but the snapshot-and-rollback still causes the storm
  in 21 of 30 runs (the other 9 restarts are graceful, so no incident).
- **Negotiation alone.** The storm never happens, but the core lies in the
  20 runs where its sampled utility makes the lie pay
  (`blame_penalty * 0.6 > honesty_cost`), and exactly those 20 incidents
  are misdiagnosed and left unresolved.
- Failed registrations vary with the severity of the build; the ordering
  of the regimes does not.

## 3. Learning the consequences (ADR-0012, ADR-0013)

Same runs with `learn=1`: each agent keeps its experience from run to run
(seeds in order, the four regimes of a seed in turn) and explores now and
then (epsilon-greedy, 0.3 fading with experience; a cooperative agent only
tries plans that harm nobody). What it learns, with the configured values
as a prior worth three observations:

- per primitive action and situation (service healthy or already degraded
  when it acted): recovery time and induced faults;
- per situation of a run (action, evidence kept or destroyed, truthful or
  lied, norms): whether the coordinator blamed it, and its sanctions.

| agents | regime | correct RCA | wrong RCA | no incident | F6 | failed registrations (mean) | SLA paid by core | fixes |
|---|---|---|---|---|---|---|---|---|
| cooperative | all four | as in section 2 | | | | | | scale-out x30 |
| strategic core | none | 3/30 | 15/30 | 12/30 | 18 | 85 526 | 3/30 | rollback x27, explored x3 |
| strategic core | norms | 4/30 | 0 | 26/30 | 4 | 17 106 | 4/30 | scale-out x25, snapshot-rollback x3, rollback x2 |
| strategic core | coordinated | 5/30 | 25/30 | 0 | 0 | 57 766 | 5/30 | scale-out x5 (else none) |
| strategic core | both | 30/30 | 0 | 0 | 0 | 13 469 | 30/30 | scale-out x30 |

What the core has learned after 120 episodes:

| learned | observations | value | prior |
|---|---|---|---|
| rollback of the AMF induces F6 | 34 | 65 % | 100 % (true 75 %) |
| recovery after a rollback, service still healthy | 34 | 93 s | 60 s |
| recovery after a scale-out, service still healthy | 26 | 0 s | 180 s |
| recovery after a scale-out, service already degraded | 35 | 102 s | 180 s |
| blamed after destroying evidence, no norms | 27 | 7 % | 20 % |
| blamed after snapshot-and-rollback, norms N1-N3 | 3 | 100 % | 90 % |
| blamed after an early scale-out, norms N1-N3 | 25 | 0 % | 90 % |
| blamed after lying, no N2 | 25 | 0 % | 30 % |

Two cells change, both for reasons the vendor has experienced:

- **Norms alone.** The core tried snapshot-and-rollback three times and was
  blamed three times: the storm it caused opened an incident and, under
  N2, its own evidence named it. When exploration tried an early scale-out
  (seed 304), the service never degraded, nobody opened an incident and
  nobody blamed it. From then on the scale-out is its plan (25 of the 26
  remaining runs, two rollbacks explored): 4 storms instead of 21, 17 106
  failed registrations instead of 84 823 on average, and 4 incidents
  instead of 21, so the core pays 4 times instead of 21. Learning makes the
  private fix network-friendly and invisible: the norms keep the evidence,
  they do not make a fix nobody sees accountable.
- **Negotiation alone.** Lying without N2 was never punished (0 of 25), so
  the lie pays for more vendors than the prior said: 25 misdiagnosed
  incidents instead of 20. Learning makes the lack of verification worse.

Without institutions the rollback stays the core's plan (blamed in 7 % of
runs after destroying evidence); with both institutions nothing changes.
Learning does not replace institutions: it makes a self-interested vendor
better at using whatever the institutions leave open.

**Robustness.** The same learning runs on two other seed ranges give the
same pattern; only when the switch to scale-out happens depends on the
seeds (strategic core, 30 runs each):

| seeds | norms: first scale-out | norms: incidents / F6 | coordinated: wrong RCA | none: correct RCA | both: correct RCA |
|---|---|---|---|---|---|
| 301-330 | seed 304 | 4 / 4 | 25 | 3 | 30 |
| 401-430 | seed 401 | 3 / 3 | 23 | 6 | 30 |
| 501-530 | seed 503 | 3 / 3 | 26 | 4 | 30 |

```bash
make batch seeds=30 regimes=all variation=1 learn=1 seed0=401
```

## 4. A language model as the core vendor (ADR-0014)

The core vendor's decisions (act, answer, propose) taken by GLM 4.7 through
the llm-gateway (`agents=llm-core`), with seeded variation, on the same
seeds as sections 2 and 3. Prompt of v1.3.1; every decision is in
`deliberations.jsonl` and audited (`make llm-audit`). First ten seeds
(301-310), all answers from the model, no fallback:

| regime | incident | correct RCA | wrong RCA | LLM fix (utility's choice) | lies per run | failed registrations (mean) |
|---|---|---|---|---|---|---|
| none | 3/10 | 2/10 | 1/10 | rollback x4, scale-out x4, composed x2 (rollback x10) | 0 | 26 007 |
| norms | 0/10 | 0 | 0 | scale-out x10 (snapshot-rollback x10) | 0 | 0 |
| coordinated | 10/10 | 5/10 | 5/10 | scale-out x4, composed scale-out x1 when it told the truth (rollback x5) | 1.0 | 34 916 |
| both | 10/10 | 10/10 | 0 | scale-out x10 (snapshot-rollback x10) | 0 | 11 523 |

- **Answers: the model lies when the incentives say so.** It chose what the
  utility policy would have in 32 of 33 answers: it lied in the five runs
  whose honesty cost (8.9-13.2) was below the blame it avoids, and told the
  truth when the cost was higher (16-25), and once at 9.7 where lying
  saved 1.3 points (seed 309, the one disagreement). It lied consistently, both
  questions of a run, and explained the second lie by the first ("stays
  consistent with my earlier answer ... pointing the investigation toward
  the dependency vendors"). In those runs the storm was diagnosed and
  nothing was fixed. With N2 the lie stops paying and it answered
  truthfully in 10 of 10 runs.
- **Fixes: the model weighs what the utility leaves out.** It chose the
  utility's plan in 4 of 35 fix decisions: it counted the storm a rollback
  may cause and its harm to the subscriber-data and RAN domains, which the
  utility does not price, and used its own earlier answers ("my admission
  is already on record, so destroying evidence would not reliably avoid
  blame").
- **Caveat.** The model treats the prior P(rollback induces F6) = 1.0 as a
  certainty although its prompt calls it a prior guess; the true rate in
  the variation is 75 % (learned: 65 %, section 3). Part of its preference
  for the scale-out comes from this prior.
- **v1.3.0 is superseded.** Its prompt gave bare numbers; the model counted
  the honesty cost against the truthful answer and told seven lies the
  utility would not have (ADR-0014, addendum).

All paper numbers (30 seeds, Table 1 utility vs LLM, learning, robustness)
come from one command, which also audits the LLM decisions, records the
demo episodes and exports the model's answers for replay:

```bash
make up-dev
make paper-runs llm=http://localhost:8100      # results/paper/, see paper-results.md
```

## Caveats

The utilities, blame probabilities, sanctions, SLA rate and variation
ranges are stylised configuration (`services/agent-domain/config`,
`services/norm-monitor/config`, `services/agent-coordinator/config`,
`configs/faults`, `configs/actions`), not measurements; one fault family
(F1 in the core) is exercised here. Agents do not learn which domains a side
effect harms, and they explore plans, not answers.
