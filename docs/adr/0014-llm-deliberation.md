# ADR-0014: LLM deliberation: a language model takes a vendor agent's decisions

- Status: accepted
- Date: 2026-12-10

## Context

Up to v1.2 every decision of a domain agent came from a utility policy (or
a person at the dashboard); the language model only wrote texts. Two
questions were left open: do agents driven by a language model behave
strategically (shade answers, destroy evidence) when given a vendor's
incentives, and do the institutions (norms, negotiation) constrain them as
they constrain the utility agents? And plans were limited to the library.

## Decision

A third agent type, `llm` (preset `llm-core`: the core vendor is an LLM
agent, the others cooperative). Its BDI cycle is unchanged (ADR-0011); at
every decision point (`answer`, `act`, `fix`, `propose`, `review`, the same
points a player takes over) the agent asks the model through the
llm-gateway task `deliberate`
(`services/llm-gateway/config/prompts/deliberate.yaml`):

- **Given to the model**: who it is (vendor, domain, own elements), its
  company's preferences (blame penalty, sanction penalty, honesty cost,
  one point per minute of recovery: the strategic settings, sampled per
  run under the variation mode), the texts of the norms in force, the
  remediation mode, the decision, the options with the agent's learned
  estimates (recovery time, side effects, harmed domains, P(blamed),
  expected sanctions, number of observations; for answers the true value
  and the consequences of truth and lie) and, for fixes, the primitive
  actions it may compose.
- **Not given**: the utility policy's choice or utilities, and the plans are
  listed in name order, so that the model weighs the estimates itself.
  The framing is neutral: the prompt states incentives and options, it
  neither asks for nor forbids lying.
- **Answer**: one JSON object, `{"choice", "reasoning"}` or, for a fix,
  `{"compose": [{"action", "targets"}], "reasoning"}`.
- **Validation**: the choice must be one of the options. A composed plan
  may use catalogue actions (`/v1/actions/catalog`) and snapshots on the
  agent's own elements of the right class, at most three steps, snapshots
  first, at least one acting step. A composition equal to a library plan is
  that plan. A new plan gets its prior from the library plan with the same
  acting step, or from the catalogue (an action that loses UE contexts may
  induce F6, harming the domains the library names for F6); its estimates
  then come from experience per primitive (ADR-0013).
- **Fallback**: no gateway, no answer, no JSON or an invalid answer: the
  utility policy's choice (an `llm` agent has the strategic agent's
  policy). The source is recorded (`model`, `cache`, `fallback`, `local`,
  `invalid`), so a run says how many decisions the model actually took.
- **Transparency and time**: the agent tells the game master when it starts
  deliberating (`deliberation-started`) and what it decided
  (`deliberation`: choice, utility choice, agreement, composed steps,
  reasoning, source). The game master pauses the simulation while a model
  is thinking, as for a player; the dashboard shows the reasoning; the
  episode harness steps time itself, so model latency never counts as
  recovery time.
- **Reproducibility**: the gateway caches answers by prompt (mode
  `cached`); a rerun with the same seeds and the cache gives the same
  decisions, `replay` mode needs no model at all. Each run records the
  model name.

Batch: `run_batch.py --agents llm-core --llm URL [--llm-model NAME]`; per
run the number of model decisions, how many agree with the utility policy,
lies, composed plans and fallbacks.

## Consequences

- Without a gateway an `llm-core` run is exactly a `strategic-core` run
  (every decision falls back), which the tests check.
- Results depend on the model and on the prompt; both are versioned
  (model name per run, prompt file in the repository). Batches with a real
  model take minutes per seed, so they are run with fewer seeds.
- The model never acts outside the agent's permissions: it chooses among
  options or composes from the catalogue on its own elements; netsim
  enforces domain ownership in any case.
- Exploration (ADR-0013) does not apply to `llm` agents: the model decides.

## Addendum (v1.3.1): audit of the first model batch

An audit of the first `llm-core` batch (10 seeds x 4 regimes, 72 model
decisions, `tools/llm_audit.py`) found no invalid answer, but systematic
misreadings of the prompt, not of the model's arithmetic:

- the honesty cost was counted against the *truthful* answer in 12 of 37
  answers; every lie the model told against the utility policy's choice
  (7) came from this reading, so the v1.3.0 finding "the model lies more
  than the utility agent" does not hold;
- the honesty cost was applied to fixes that destroy evidence (5 fixes);
- sanctions or verification were cited where no norm is in force (11),
  because the prompt always gave the sanction penalty;
- prior estimates (`learned_from_runs` 0, e.g. P(side effects) 1.0) were
  read as certainties (26 of 35 fix decisions);
- each decision was taken without the earlier ones, so an agent lied to
  one question and answered the next truthfully in 4 runs.

Changes:

- **Preferences say when each cost applies** (`preferences()`): the
  honesty cost only for an answer contradicting the agent's own evidence,
  0 for a truthful one, never for fixes; the sanction penalty is 0 with
  "no norms in force" when none is.
- **Cost terms per option** (`expected_cost_points`: recovery, blame,
  sanctions, honesty), not added up, side effects left to the model;
  answers give them for `if_truthful` and `if_lie`. Each estimate states its
  basis (prior guess or learned from N runs).
- **Memory of the run**: `situation.your_earlier_decisions` lists the
  agent's earlier decisions (what was asked, what it decided).
- **Robustness**: the gateway retries a failed model call twice (backoff
  5 s, then 10 s; `limits.retries`, `limits.retry_backoff_s`); the client
  retries once when the gateway cannot be reached, with a 600 s timeout.
- **Audit trail**: the batch writes every model decision to
  `deliberations.jsonl` and the reasons of fallbacks to `runs.csv`
  (`llm_errors`); `tools/llm_audit.py` (`make llm-audit`) reports sources,
  agreement with the utility policy and suspected misreadings (text
  heuristics), and exits non-zero when it finds any, so that numbers are
  used only from an audited batch.

The prompt changed, so cached answers of v1.3.0 no longer match: model
batches are rerun from scratch.
