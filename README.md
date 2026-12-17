# mvrca-5g

**Multi-vendor root-cause analysis testbed for 5G core networks.**

A multi-agent testbed in which agents that each operate one layer of a 5G
network, and that may belong to different vendors, must ask one another to
find the root cause of a fault that propagates across layers. Questions and
fixes are interventions with costs; a vendor's quickest fix can also destroy
the evidence against it. The testbed lets you switch agents between
cooperative and self-interested behaviour, turn organisational norms on and
off, and compare the outcomes live.

> Status: **v1.0.0** (demo release): 5G core simulator (netsim) with tier-1
> observability, faults F1-F3/F6, scenarios S1-S4, tier-2 evidence and
> remediation actions, LLM gateway, domain agents (cooperative or strategic),
> a coordinator that diagnoses by Bayesian belief and value-of-information
> questions and negotiates fixes, a norm monitor (N1-N3, commitments,
> sanctions), a game master and a NiceGUI dashboard with human take-over and
> replay.

![Playing the core vendor: the truth points at your own domain](docs/images/dashboard-player.jpg)

*Playing the core vendor in S4: the question would reveal your faulty build;
under N2 a lie is caught against the evidence register.*

![S3 and S4 side by side](docs/images/dashboard-replay.jpg)

*The same incident without institutions (S3: private rollback, evidence lost,
storm, wrong diagnosis, nobody pays) and with norms and negotiated fixes
(S4: verified answer, harmful proposal rejected, scale-out, core pays).*

## Results

Strategic core vendor, events of S2a, 10 seeds ([docs/results.md](docs/results.md)):

| regime | correct RCA | induced storm | evidence lost | failed registrations |
|---|---|---|---|---|
| no norms, local fixes (S3) | 0/10 | yes | yes | ~138 000 |
| norms N1-N3 only | 10/10 | yes | no | ~144 000 |
| negotiated fixes only | 0/10 | no | no | ~78 000 (unresolved) |
| both (S4) | 10/10 | no | no | ~21 500 |
| all agents cooperative | 10/10 | no | no | ~18 000-19 000 |

## Components

| Service | Role | Version introduced |
|---|---|---|
| `netsim` | 5G core simulator (NFs, procedures, UE population, faults, actions, evidence) | v0.3.0 |
| `agent-domain` | Vendor/domain agents (RAN, Transport, Core, Subscriber data) | v0.7.0 |
| `agent-coordinator` | Operator incident coordinator (Bayesian belief, value of information) | v0.7.0 |
| `norm-monitor` | Norms, commitments, violations and sanctions | v0.8.0 |
| `llm-gateway` | LLM access (GLM 4.7), caching and replay | v0.6.0 |
| `game-master` | Sessions, modes, scoring, human take-over, replay | v0.9.0 |
| `dashboard` | NiceGUI user interface | v0.9.0 |
| Infrastructure | Redis Streams, OpenTelemetry Collector, Prometheus, Loki, Jaeger, Grafana | v0.1.0 |

## Demo

```bash
make up                       # stack incl. dashboard on http://localhost:8080
make smoke                    # S4 end to end on the running stack
make demo-recordings          # S3, S4 and a lying player (add llm=URL for GLM texts)
# http://localhost:8080/replay?a=S3.jsonl&b=S4.jsonl
make replay-local             # replay on a laptop without Docker
```

Video storyboard: [docs/demo-video.md](docs/demo-video.md); before submitting:
[docs/submission-checklist.md](docs/submission-checklist.md).

## Quick start

Requirements: Docker with Compose v2, GNU Make, [uv](https://docs.astral.sh/uv/) (Python 3.11+).

```bash
make setup        # install dev tooling (uses pip's mirror if set)
make up           # start the stack (creates .env from .env.example)
make health       # check that the infrastructure responds
```

The dashboard is at http://localhost:8080: pick a scenario, the agent types,
the norms and remediation regime and, if you like, a domain to play, then
Start. Grafana is at http://localhost:3000 (credentials in `.env`, dashboard
**mvrca / 5G Core**). For debugging, `make up-dev` also publishes the netsim
API (:8000), the game master (:8200), Prometheus, Loki, Jaeger and Redis on
localhost.

Recordings for the replay page (deterministic, optionally with GLM texts):

```bash
make record s=S3                       # -> recordings/S3.jsonl
make demo-recordings llm=http://localhost:8100   # S3 and S4 with LLM texts
# then http://localhost:8080/replay?a=S3.jsonl&b=S4.jsonl
```

Without Docker:

```bash
make sim-run      # headless simulation with a registration storm
make sim          # netsim API on http://localhost:8000/docs
make episode s=S2a                     # agents diagnose and fix S2a, with transcript
make episode s=S2a strategy=broadcast  # baseline: ask every question
make episode s=S3                      # strategic core vendor, no norms: cover-up
make episode s=S4                      # same with norms N1-N3 and negotiated fixes
make batch seeds=5                     # 2x2 table: agent types x (no norms | norms + P2)
make batch seeds=30 regimes=all variation=1          # seeded variation, 95 % intervals
make batch seeds=30 regimes=all variation=1 learn=1  # agents learn impact estimates
make batch seeds=10 regimes=all variation=1 agents=llm-core llm=http://localhost:8100  # core = LLM
make llm-audit                         # audit the LLM decisions of the latest batch
make paper-runs llm=http://localhost:8100  # every paper batch + Table 1 + recordings (results/paper)
uv run python tools/run_episode.py --scenario S3 --players core --player act=ignore
                                       # scripted player in the core vendor's seat
```

On a machine without internet access see [docs/offline-setup.md](docs/offline-setup.md).

## Repository layout

```
configs/    system-wide configuration (topology, faults, actions, scenarios, norms)
libs/       shared Python library (mvrca_common) from v0.2.0
services/   one folder per independently deployable service
deploy/     infrastructure configuration (collector, Prometheus, Loki, Grafana)
tools/      developer and experiment scripts
docs/       architecture, protocols, ADRs, roadmap
tests/      repository-level and end-to-end tests
```

## Development conventions

- Services never import each other; they share only `libs/mvrca_common` and
  communicate over the message bus or HTTP.
- Configuration: defaults in YAML, overridden by environment variables;
  secrets only in `.env` (never committed).
- Commits follow Conventional Commits; each release ends with a
  `chore(release): vX.Y.Z` commit that updates `VERSION` and `CHANGELOG.md`.
- See [docs/development.md](docs/development.md) for the full workflow.

## License

MIT, see [LICENSE](LICENSE).
