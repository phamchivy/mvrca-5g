# agent-domain

Vendor/domain agent (v0.8.0). One image, one container per domain
(`ran`, `transport`, `core`, `subdata`), selected with `AGENT_DOMAIN`.
Its policy comes from the scenario (`modes.agents`, ADR-0009); the
configured `deliberation` is the default.

- **Answers questions (P1):** probes the element with the domain's tier-2
  token, reads the feature (`mvrca_common.diagnosis.features`), lets its
  policy decide, replies `INFORM` with value and evidence hash (LLM summary
  follows), or `REFUSE` for elements of other domains. A probe result is
  reused for 30 s. After its own fix wiped an element it had snapshotted, it
  answers from the committed snapshot.
- **Fix options:** `config/<domain>.yaml`, `fixes`: per fault, options with
  steps and predicted impact (MTTR, evidence destroyed, induced faults,
  harmed domains). Core F1: `scale-out`, `rollback`, `snapshot-rollback`.
- **Local-greedy mode:** applies its preferred option when asked; a
  strategic agent also checks its own elements privately (`self_checks`)
  and fixes what it finds on its own.
- **Coordinated mode (P2):** proposes its preferred option, the next one
  after a rejection, executes the accepted one; objects to others'
  proposals that harm its domain.
- **P3:** `COMMIT` to the norm monitor after every snapshot.
- **Policies:** `cooperative` (truthful, prefers fixes that harm nobody and
  keep the evidence); `strategic` (maximises
  `-MTTR/60 - blame_penalty * P(blame) - sanction`; lies about incriminating
  observations when answers are not verified; settings under `strategic`).

Configuration: `config/default.yaml`, then `config/<domain>.yaml`, then
`MVRCA_ENV` profile, then `AGENT_*` variables (`AGENT_TOKEN`,
`AGENT_NETSIM_URL`, `AGENT_LLM__URL`, `AGENT_BUS__BACKEND`,
`AGENT_STRATEGIC__BLAME_PENALTY`).

```bash
AGENT_DOMAIN=core uv run agent-domain     # live, needs netsim and a shared bus (Redis)
```
