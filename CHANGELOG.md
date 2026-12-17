# Changelog

All notable changes to this project are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.4.1] - 2026-12-14

### Fixed
- `llm_audit.py`: "honesty-on-truth" only counts the honesty *cost* (next to a
  number, not 0) and no longer the virtue ("so honesty is the cost-minimizing
  answer"); "honesty-in-fix" accepts "never applies to fixes" and "already
  been honest"; "sanction-without-norms" no longer matches "verifiable". Only
  fallbacks and the two honesty checks fail the audit; the others are
  reported. On the v1.3.0 audit file it still finds the 8 inverted readings
  and 5 honesty costs on fixes; on the v1.4.0 paper batch, none.
- Dashboard: a reloaded page shows the running session's agents and regime
  presets and seed instead of "from scenario".

## [1.4.0] - 2026-12-11

### Added
- `make paper-runs llm=URL [llm_learn=1]` (`tools/paper_runs.sh`): every
  batch of the paper in `results/paper/` (main, learning, robustness of
  learning on seeds 401 and 501, LLM core vendor on the same 30 seeds,
  optionally LLM with learning), the LLM audits, Table 1, the demo
  recordings and the export of the gateway cache for replay elsewhere.
- `tools/paper_table.py` (`make paper-table`): Table 1 as LaTeX
  (`tab-results.tex`, utility vs LLM per regime on the seeds both batches
  share, cooperative reference) and `paper-results.md` with 95 % intervals,
  the LLM audits, learning and robustness.
- LLM scenes in `make demo-recordings llm=URL`: S2a, seed 302, variation,
  llm-core under "coordinated" (it lies) and "both" (it tells the truth).
- `make play s=... [seed= agents= regime= variation=1]`: start a session on
  the running stack as the dashboard does (rehearsing the video's scenes).
- `run_batch.py --name`: fixed output directory.

### Fixed
- `llm_audit.py`: the check "honesty cost counted against the truthful
  answer" no longer flags correct readings ("truthful costs 22 while lying
  costs 28 (7 blame + 21 honesty)"), nor the honesty cost of a later answer
  mentioned in a fix decision.

### Changed
- `docs/results.md` section 4 (the LLM core vendor), `docs/demo-video.md`
  (run at the company, record at home from the cache).

## [1.3.1] - 2026-12-11

### Fixed
- LLM deliberation prompt (ADR-0014 addendum): each cost now says when it
  applies. The honesty cost was read as a cost of telling the truth (all
  lies against the utility choice in the first model batch came from this),
  applied to fixes, and sanctions were cited where no norm is in force.
  Options carry their cost terms (`expected_cost_points`) and the basis of
  each estimate (prior guess or learned); answers give the cost terms of a
  truthful answer and of a lie.
- An `llm` agent's decisions are no longer taken in isolation: the prompt
  lists its earlier decisions of the run (`your_earlier_decisions`).
- Transient model failures: the gateway retries a failed call twice with
  backoff (`limits.retries`, `limits.retry_backoff_s`); the client retries
  once when the gateway is unreachable; client timeout 600 s.

### Added
- Batch output `deliberations.jsonl` (every model decision with its
  reasoning) and the `llm_errors` column in `runs.csv`.
- `tools/llm_audit.py` / `make llm-audit [dir=...]`: sources, fallback
  reasons, agreement with the utility policy and suspected misreadings;
  non-zero exit when anything is found.

### Note
- The prompt changed: v1.3.0 model batches are superseded and must be rerun
  (the gateway cache does not carry over).

## [1.3.0] - 2026-12-10

### Added
- Agent type `llm` and preset `llm-core` (ADR-0014): a language model takes
  the domain agent's decisions (answer, act, fix, propose, review) through
  the llm-gateway task `deliberate`, given the vendor's preferences, the
  norms in force and the agent's learned estimates (not the utility
  choice). Fix decisions may compose new plans from catalogue actions on
  the agent's own elements (validated: at most three steps, snapshots
  first); invalid or missing answers fall back to the utility policy.
- Deliberation notices to the game master (`deliberation-started`,
  `deliberation` with the model's reasoning); the game master pauses the
  run while a model thinks; the dashboard shows the reasoning.
- `run_batch.py --agents`, `--llm`, `--llm-model` (`make batch agents=llm-core
  llm=URL`); per run: model decisions, agreement with the utility policy,
  lies, composed plans, fallbacks. `NetsimClient.action_catalog()`.

### Changed
- Batch tables print large numbers as `17 148 [14 066-20 539]`.
- The default batch runs the presets `cooperative,strategic-core` only.

## [1.2.3] - 2026-12-10

### Fixed
- Batch intervals of means use a seeded percentile bootstrap instead of a
  Student t interval, which gave negative bounds for counts that are mostly
  0; the summary shows them as `[low-high]`.

### Added
- `make batch seed0=N`; robustness of the learning results over three seed
  ranges in `docs/results.md`.

## [1.2.2] - 2026-12-10

### Changed
- Experience is kept per primitive action (`rollback:amf`, `scale_out:amf`,
  ...) instead of per plan; plans are estimated from their steps, so a plan
  never executed gets estimates from its primitives (ADR-0013).
- Recovery times are learned per situation (service healthy or already
  degraded when the action ran) and plans are compared within the current
  situation: an early fix no longer looks better than the same fix made
  late.
- The strategic utility and the decision to lie use learned P(blamed) and
  expected sanctions per situation (action, evidence kept or destroyed,
  truthful or lied, norms); the `blame_if_*` and `sanction_penalty`
  settings are the prior.
- Experience file format 2 (files of 1.2 are ignored with a warning).

### Added
- Exploration in the learning mode (`modes.learning`, `run_batch.py
  --learn`): epsilon-greedy over applicable plans, fading with experience
  (`experience.epsilon`, `experience.epsilon_decay`).
- Agents read the coordinator's diagnosis and the norm monitor's sanctions
  (broadcasts) as verdicts on their own conduct.
- `learning.csv` columns per primitive and situation and per institutional
  situation.

Without carried experience all results are those of 1.2.1.

## [1.2.1] - 2026-12-09

### Fixed
- Batch runs kept every episode's simulator in memory (about 75 MB per
  episode); the harness now frees it when an episode ends.

## [1.2.0] - 2026-12-08

### Added
- Seeded variation (ADR-0012), scenario mode `variation` (`run_batch.py
  --variation`, `run_episode.py --variation`, `make batch variation=1`,
  `make episode variation=1`, switch in the dashboard, `variation` in the
  game master's start request): fault severity (`vary` in fault configs),
  action outcomes (`vary` in action configs; a rollback or restart of the
  AMF causes F6 with probability 0.75), tier-2 measurement noise
  (`tier2.noise_cv`) and strategic agents' parameters (`strategic.vary`:
  blame penalty, honesty cost), all seeded by the run's seed.
- Impact estimates learned from experience (`agent_domain.experience`):
  after a fix the agent observes the service recovery time (tier 1) and
  whether the plan induced a fault; estimates combine the configured prior
  (`experience.prior_weight`) with the observations; experience outlives
  runs (`experience.path`, `EpisodeConfig.experience`,
  `run_batch.py --learn`, `make batch learn=1`, `learning.csv`).
- Plans carry `p_induce` (probability of their side effects) and
  `observations`; P2 proposals state them; the dashboard shows them.
- Batch summary: incident rate, fix plans carried out, 95 % intervals
  (Wilson for rates, Student t for means) with variation or learning.
- Agents know the run's seed (`Agent.seed`).

### Changed
- A strategic agent lies without N2 only when it pays:
  `blame_penalty * (blame_if_evidence - blame_if_lie) > honesty_cost`
  (defaults: it does, as before).
- Agents object when the probability of harm to their domain is at least
  `objection_threshold` (0.25; certain harm as before without experience).
- The cooperative policy ranks plans by expected harm, then evidence, then
  MTTR (same order as before without experience).

Without the variation mode and without carried experience all results are
those of 1.1.0.

## [1.1.0] - 2026-12-08

### Changed
- Domain agents are explicit BDI agents (ADR-0011): beliefs
  (`agent_domain.bdi.Beliefs`), desires per policy, goals posted by events
  (`answer`, `fix`, `review`), a plan library with context conditions
  (`plans:` in `config/<domain>.yaml`; `fixes:` is still read) and
  intentions with stage and status. A rejected P2 proposal drops the
  intention and the goal is deliberated again (reconsideration).
  Behaviour is unchanged: batch runs are identical to 1.0.0.
- `Policy.rank_fixes` is now `rank_plans`; `FixOption` is `Plan` (alias kept).

### Added
- `DomainAgent.mental_state()`; episode results carry it per agent
  (`result["agents"]`).
- Decision requests carry the agent's goal and desires; the player's card
  shows them.

## [1.0.0] - 2026-12-01

Demo release.

### Added
- `docs/results.md`: agent types x four regimes over 10 seeds, with the
  reading of the table; `docs/demo-video.md`: 5-minute storyboard and
  preparation; `docs/submission-checklist.md`; dashboard screenshots in the
  README.
- `make smoke [s=S3]` (`tools/smoke_live.py`): end-to-end check of the
  running stack through the game master.
- `make demo-recordings [llm=URL]` also records S4 with a player who lies
  (caught by N2); `make replay-local` replays recordings without Docker;
  `make bundle` packs recordings (and the LLM cache export) into `dist/`.
- `make anonymity` (`tools/check_anonymity.py`): scans tracked files and
  recordings for terms listed in the git-ignored `.anonymity-terms`, private
  addresses and e-mail addresses.

### Fixed
- Coordinator: recovery is detected by observed time, not by sample count,
  so incidents close on a live stack running faster than x1 (they were
  closed unresolved after 30 minutes).
- Live agents and the game master reset when the same scenario is started
  again (stale player decisions kept the simulation paused).
- The dashboard opens on the running session's scenario and player.

### Changed
- All packages 1.0.0.

## [0.9.0] - 2026-12-01

### Added
- `game-master` service (ADR-0010): sessions with presets (agents, regimes)
  and players, pause/resume/speed, live session events, recordings of every
  live scenario, player decision relay that pauses the simulation, replay
  API; `GM_LIVE=false` serves recordings only.
- `dashboard` service (NiceGUI 2.24): live page (topology, KPIs, incident and
  belief, questions with evidence and N2 checks, conversation, P2 rounds,
  norms and accountability, RCA report, player cards) and replay page (one
  or two recordings side by side, x1-x60, seek, `?a=&b=&at=` links); ground
  truth hidden until switched on.
- Human take-over: domains in `modes.players` ask the player for every
  decision (protocol `game`: answer truthfully or lie, fix, proposal,
  objection, private alert); the policy decides after `player.timeout_s`.
- Recordings (`mvrca_common.recording`): `make record s=S3`,
  `make demo-recordings [llm=URL]`; `run_episode.py --record --players
  --player KIND=CHOICE`; scripted player in the harness.
- Mode presets in `configs/modes/default.yaml` (shared by the game master,
  dashboard and batch tool).
- netsim KPI events carry per-element status (CPU, drop, latency, replicas,
  version) and NG resets per link; `create_app(bus=...)` for an in-process
  shared bus; client methods pause/resume/set_speed/scenarios.
- Compose services `game-master` and `dashboard` (http://localhost:8080),
  `recordings/` shared with the host; `make recordings`.

### Changed
- The episode harness shares one bus with netsim (recordings contain sim
  events); results are unchanged.
- mvrca-common, netsim, agent-domain 0.9.0; new game-master and dashboard
  0.9.0.

## [0.8.0] - 2026-12-01

### Added
- Strategic agents (ADR-0009): fix options with predicted impact per fault
  (`services/agent-domain/config/<domain>.yaml`), a strategic policy that
  maximises `-MTTR/60 - blame_penalty * P(blame) - sanction`, lies about
  incriminating observations when answers are not verified, and in
  local-greedy mode monitors its own elements privately and fixes on its
  own (core: rollback before any alarm).
- `norm-monitor` service: N1 (snapshot before a destructive fix), N2
  (answers verified against the evidence register), N3 (adverse inference),
  P3 commitments; sanctions ledger; `NormEvent`s on `norm.events`;
  definitions in `configs/norms/default.yaml`.
- Protocol P2 in coordinated mode (Contract Net): call for proposals,
  `PROPOSE` with impact, review, `OBJECT` from harmed domains,
  `ACCEPT-PROPOSAL` / `REJECT-PROPOSAL`.
- Coordinator: waits for N2 verification, replaces lies by the verified
  value and lowers the liar's trust, applies N3 adverse inference, SLA
  penalty (owner of a diagnosed fault pays rate x MTTR).
- Scenario modes reach the agents: `POST /v1/scenarios/{id}/start` accepts
  `modes`, `/v1/state` reports them, agents get `on_scenario`.
- netsim `GET /v1/evidence/{id}` (admin register entry with hash).
- Episode outcome metrics (failed registrations, UE-minutes lost, induced
  faults, evidence lost, own actions, violations, sanctions, SLA) and
  `--agents` / `--regime` options (`make episode s=S2a agents=strategic-core
  regime=both`).
- `tools/run_batch.py` (`make batch seeds=5 [regimes=all]`): agent types x
  regimes table in `results/batch/<time>/`.
- `make live s=S4`: start a scenario on the running stack (`make up-dev`).
- End-to-end tests for S3, S4 and an N2-caught liar; compose service
  `norm-monitor`.

### Changed
- `run_live(agent, bus, state, poll_s)` polls netsim's state (time, scenario,
  modes) instead of a clock.
- Domain agents read features at the evidence's creation time (identical to
  the monitor's re-extraction); a fault already fixed by the agent is not
  fixed twice.
- RCA report prompt: Accountability section (norm events, SLA). Cached
  RCA texts from earlier versions no longer match (new prompt).
- mvrca-common, netsim, agent-domain, agent-coordinator, llm-gateway 0.8.0.

## [0.7.2] - 2026-12-01

### Fixed
- The RCA report fell back to the template: the LLM client gave up after
  30 s while the model needed longer. Client timeouts are now 300 s
  (agents, coordinator, harness; the gateway waits up to 180 s per call).
- Template fallbacks carry their reason (`error`) in the message, and
  `run_episode.py` prints it.

## [0.7.1] - 2026-12-01

### Fixed
- LLM texts were templates with GLM: the prompt token caps (120-700) were
  used up by the model's reasoning, leaving an empty answer. No
  `max_tokens` is sent by default (optional cap per model file); model
  timeout 180 s.
- An empty model answer is reported as an error (`empty content
  (finish_reason=...)`), falls back to the template and is not cached.
- An unknown default model (e.g. an old `LLM_MODEL=glm-4.7` in `.env`) is
  logged at start-up and `/health` returns 503, so `make health` fails.

### Changed
- Agents answer at once with the value and evidence hash; the LLM summary
  follows as an `answer-summary` message, and the coordinator writes the
  RCA report in the background, so diagnosis never waits for the model.
- `run_episode.py` prints the RCA report and how many LLM texts came from
  the model, the cache or templates, with a warning if any fell back.

## [0.7.0] - 2026-12-01

### Added
- Diagnosis model in `mvrca_common.diagnosis` (ADR-0008): tier-1 and tier-2
  binary features, question catalogue (`configs/diagnosis/questions.yaml`),
  naive-Bayes belief with per-agent trust, value of information.
- `tools/calibrate.py` (`make calibrate`): Monte-Carlo estimate of
  P(feature | fault) for F1, F2, F3, F6; committed
  `configs/likelihood/default.json`.
- Agent runtime in `mvrca_common.agents`: Agent base class, live runner,
  netsim client.
- `agent-domain` service (ran, transport, core, subdata): answers P1
  questions with tier-2 evidence and hashes, refuses other domains'
  elements, applies configured fixes.
- `agent-coordinator` service: incident detection, Bayesian diagnosis,
  question strategies voi / broadcast / tier1, confirmation from the
  suspect's domain, fix request, recovery and MTTR, RCA report.
- Episode harness (`tools/episode.py`, `make episode s=S2a`) and end-to-end
  tests (`make e2e`).
- Compose services agent-ran, agent-transport, agent-core, agent-subdata,
  coordinator; `docs/protocols.md`.

### Changed
- mvrca-common 0.7.0; netsim 0.7.0 (`Tier2Service.inspect`); HTTP client
  logs at WARNING.

## [0.6.0] - 2026-11-30

### Added
- `llm-gateway` service (ADR-0007): OpenAI-compatible provider, one YAML
  file per model (`glm-4.7-cc`, `glm-5.3`, `offline`) with the API key taken
  from the variable it names, prompt templates per task
  (`summarize_evidence`, `render_message`, `rca_report`) with template
  fallbacks, SQLite answer cache, modes live/cached/replay/offline,
  concurrency and rate limits, `<think>` blocks stripped.
- API: `/v1/models`, `/v1/mode`, `/v1/tasks/{task}`, `/v1/chat`,
  `/v1/cache/stats`.
- `mvrca_common.llm.LlmClient` with local fallback when the gateway is
  unreachable.
- Compose service with a named cache volume; `make llm-cache-export`,
  `make llm-cache-import`; `.env`: `OPENAI_API_KEY`, `LLM_MODEL`,
  `LLM_MODE`, `LLM_BASE_URL`.

### Changed
- `make lock-export` exports every service (`SERVICES` in the Makefile);
  `mvrca-common` depends on httpx.

## [0.5.1] - 2026-11-30

### Fixed
- Scenario warm-up is no longer exported (no rate spike or gap in Grafana
  when a scenario starts).

## [0.5.0] - 2026-11-30

### Added
- Tier-2 evidence in netsim (ADR-0006): internal history of every element,
  per-domain probes (counters, memory-state, debug-log, trace,
  software-version, config-history, pcap) with load cost, snapshots,
  evidence register with SHA-256 content hashes.
- Evidence destruction: restarts and rollbacks wipe in-memory state and
  record what was lost, by which action, and whether a recent snapshot
  preserved it.
- Remediation actions with side effects (`configs/actions`): rollback,
  restart, scale_out, overload_control, revert_route, failover,
  restart_gnb. F6 is induced by AMF rollback/restart and gNB restart.
- Probe catalogue `configs/probes`.
- API: `/v1/tier2/{domain}/probe|snapshot|evidence` (X-Domain-Token),
  `/v1/actions` (catalogue, log, pending, execute), `/v1/evidence`,
  `/v1/evidence/destroyed`.
- `netsim-run --action DOMAIN:ACTION:TARGETS@T`; metric
  `netsim_actions_total`; dashboard operations row and action annotations.
- mvrca-common 0.5.0: probe/action/destruction schemas.

### Changed
- Overload control (cause #22) stops rejected registrations before the
  SBI NFs.
- Initial version, route and DB-node configuration appear in the
  history (so a revert knows the previous revision).

## [0.4.0] - 2026-11-30

### Added
- Fault injection in netsim: catalogue (`configs/faults/`) with F1 (AMF
  build with a memory leak), F2 (route change dropping N2 traffic), F3
  (slow primary UDR node), F6 (UE context loss) and benign changes C1, C2;
  injectors registered by kind; faults clear when their cause is removed
  and record who removed it.
- Scenarios S1, S2a, S2b, S3, S4 (`configs/scenarios/`): seed, warm-up,
  timed injections, ground truth, agent modes; reproducible runs.
- API: `/v1/faults` (catalogue, inject, clear), `/v1/scenarios` (list,
  start, current), `/v1/control/reset`; `sim.truth` stream for ground truth.
- `netsim-run --scenario/--fault/--list`; `make scenarios`, `make scenario`.
- Network model: worker pools of synchronous NFs, SCTP retransmission with
  exponential back-off, NG association resets (transport loss or AMF
  overload), SBI retries, version/config/route history.
- Alarms `UE_REGISTERED_LOW` and `NG_RESET`; metrics `netsim_nf_info`
  (versions), `netsim_ue_registered_ratio`, `netsim_ng_resets_total`,
  `netsim_link_messages_rate`.
- ADR-0005: tiered observability.

### Changed
- **Breaking (mvrca-common 0.4.0):** tier-1 `NfMetrics` without
  `queue_depth`/`memory_mb`; `LinkMetrics` without latency, loss and
  retransmissions; NF `latency_ms` is the response time seen by callers.
  Typed `ScenarioSpec` with `ScenarioEvent`s; `FaultSpec`, `FaultInstance`.
- Prometheus and Grafana show only tier-1 data; link failures are reported
  by the gNB; callers log the 504s of the NFs they wait for.
- Drop ratio is the share of the tick's requests that time out.
- gNB capacity 1000 units/s; topology carries versions, dependencies,
  worker pools, routes and DB nodes.
- Shorter span export delay so trace roots arrive with their children.

### Removed
- `LINK_LOSS` alarm; `netsim_nf_memory_mb`, `netsim_nf_queue_depth`,
  `netsim_link_latency_ms`, `netsim_link_loss_ratio`,
  `netsim_sctp_retransmissions_total` metrics.

## [0.3.2] - 2026-11-30

### Fixed
- `make health` reported loki, otel-collector, jaeger and netsim as failing
  on hosts whose Docker writes `search .` into containers' resolv.conf:
  busybox wget in the Prometheus image cannot resolve service names there.
  Cross-container checks now use Python in the netsim container.

### Added
- `make health` checks that all Prometheus scrape targets are up.

## [0.3.1] - 2026-11-30

### Fixed
- `make setup` failed on machines that reach PyPI only through a mirror
  (Nexus): uv does not read pip's configuration and `uv.lock` records PyPI
  download URLs. The Makefile now detects the mirror from pip's
  configuration (or `PIP_INDEX_URL`) and installs the versions pinned in
  `uv.lock` from it with `uv export` + `uv pip sync`, without rewriting
  `uv.lock`.

### Added
- `make doctor`: shows the install mode (online/mirror), index, uv and
  Python versions.
- `PIP_TRUSTED_HOST` for image builds behind plain-HTTP or self-signed
  mirrors; `make env` prefills `PIP_INDEX_URL` and `PIP_TRUSTED_HOST`.

### Changed
- Makefile targets and git hooks use `uv run --no-sync` in mirror mode
  (hooks always), so they never install packages or touch `uv.lock`.
- `make setup` no longer installs git hooks; `make hooks` does, so the
  Makefile no longer needs local edits (which block `git am`).

## [0.3.0] - 2026-11-30

### Added
- `netsim` service (uv workspace member, own config, `.env.example`,
  Dockerfile, tests):
  - topology of four vendor domains (`configs/topology/default.yaml`):
    3 gNBs, N2/N3 links, AMF, SMF, UPF, NRF, NSSF, PCF, AUSF, UDM, UDR;
  - time-stepped NF-level fluid-queue model with capacity, backlog bounded
    by the request timeout, drops, latency, CPU and memory;
  - N2 (SCTP retransmission) and N3 (GTP-U) link model;
  - UE population per gNB with T3512, T3511 retries and attempt counter,
    T3502 and T3346 back-off; registration, PDU session establishment and
    release, deregistration, NRF heartbeats;
  - Prometheus metrics on `/metrics/`, alarm rules with raise/clear hold
    times, failure and health logs and sampled traces per NF over OTLP,
    KPI snapshots and alarm events on the bus (`sim.events`);
  - REST API: health, topology, state, tier-1 KPIs and history, alarms,
    controls (pause, resume, speed, load, step, re-registration storm);
  - `netsim-run` headless CLI.
- Grafana dashboard "mvrca / 5G Core" and the Prometheus scrape job.
- Makefile targets `sim`, `sim-run`, `build`, `lock-export`.
- ADR-0004: Prometheus metrics from netsim and the simulation model.

### Changed
- `make up` and `make up-dev` build images; `up-dev` publishes the netsim
  API on 127.0.0.1:8000.
- `make health` also checks netsim.

## [0.2.0] - 2026-11-30

### Added
- `mvrca-common` library (uv workspace member):
  - schemas: ACL messages (FIPA-style performatives, protocols P1-P3),
    simulator events, tier-1 KPI snapshot, alarms, evidence items with
    content hash, topology, scenario placeholder, stream names;
  - message bus interface with in-process and Redis Streams backends,
    replay via `read_range`;
  - layered configuration loader (YAML defaults, profile, env overrides);
  - JSON logging and OpenTelemetry traces/logs over OTLP/HTTP with one
    provider per logical service.
- `tools/check_repo.py` and `make hygiene` (offline YAML/secret/size checks).
- `docs/offline-setup.md` (Nexus/Harbor mirrors, offline hooks).

### Changed
- Root project is now a uv workspace.
- pre-commit hooks run locally from `.venv` (no GitHub downloads).
- `IMAGE_REGISTRY` prefix for all images; `PIP_INDEX_URL` for image builds.
- OTLP endpoint uses HTTP (port 4318).

## [0.1.0] - 2026-11-30

### Added
- Monorepo skeleton: `configs/`, `libs/`, `services/` (netsim, agent-domain,
  agent-coordinator, norm-monitor, llm-gateway, game-master, dashboard),
  `deploy/`, `tools/`, `docs/`, `tests/`.
- Developer tooling: uv-managed dev dependencies, ruff, mypy, pytest,
  pre-commit, Makefile targets (`setup`, `check`, `up`, `up-dev`, `down`,
  `health`, `config`, `clean`).
- Infrastructure stack in Docker Compose: Redis Streams bus, OpenTelemetry
  Collector, Prometheus, Loki, Jaeger, Grafana (only Grafana published).
- Grafana provisioning (datasources, infrastructure dashboard).
- Documentation: architecture, ADR-0001 to ADR-0003, roadmap, development
  workflow.
- Repository smoke tests; dev dependencies pinned in `uv.lock`.
