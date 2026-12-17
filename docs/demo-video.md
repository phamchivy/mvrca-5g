# Demo video (4 minutes)

The model (GLM) is only reachable from the company machine. Everything that
needs it is run there once (`make paper-runs`); the video is then recorded
at home, live, with the model's answers replayed from the gateway cache.

## 1. Company machine: run everything

```bash
make up-dev                                        # stack, gateway on :8100 (mode cached)
make smoke && make smoke s=S3                      # live stack works end to end
make paper-runs llm=http://localhost:8100          # batches, audits, Table 1,
                                                   # recordings, data/llm-cache.sqlite
```

Then rehearse the live LLM scenes once on the stack, so that the answers to
the live agents' prompts are in the cache too (dashboard, or):

```bash
make play s=S2a seed=302 agents=llm-core regime=coordinated variation=1
#   ... wait for the RCA report on the dashboard, then
make play s=S2a seed=302 agents=llm-core regime=both variation=1
make llm-cache-export                              # again: now with the live answers
make anonymity                                     # nothing identifying in files or recordings
```

Copy the whole project directory home, without `.venv/` and `.env`
(`data/llm-cache.sqlite`, `results/` and `recordings/` are in it):

```bash
tar czf mvrca-5g-$(cat VERSION).tar.gz --exclude=.venv --exclude=.env \
  --exclude='__pycache__' --exclude='.*_cache' mvrca-5g
```

## 2. Home: live stack with the cached answers

```bash
tar xzf mvrca-5g-*.tar.gz && cd mvrca-5g
uv sync                                            # or docs/offline-setup.md
make env && sed -i 's/^LLM_MODE=.*/LLM_MODE=replay/' .env   # replay: cache only, no network
make up-dev
make llm-cache-import                              # load data/llm-cache.sqlite
```

- Dashboard: http://localhost:8080 (live and `/replay`), Grafana:
  http://localhost:3000 (dashboards "5G core" and "Infrastructure").
- In replay mode a prompt that is not in the cache gets the template
  answer: the dashboard shows the deliberation's source (`cache` or
  `fallback`). LLM scenes must use exactly the rehearsed settings (S2a,
  seed 302, variation on, llm-core, coordinated or both). If a scene shows
  `fallback`, use its recording instead (`/replay`), recorded from the same
  run: `S2a-llm-coordinated-302.jsonl`, `S2a-llm-both-302.jsonl`.
- Scenes without the LLM (S3, S4, a player's seat) run live as they are.

Record the screen at 1920x1080, browser zoom 80-90 %, dashboard in a clean
profile. Speeds: replay x10 to x30, live x5.

## Storyboard

| Time | Screen | Say |
|---|---|---|
| 0:00-0:20 | Live page, idle topology (RAN, transport, core, subscriber data: four vendors) | A 5G incident crosses vendor domains. Each vendor's agent holds the evidence of its own domain, answers questions about it, and can fix it, and the quickest fix can erase the evidence against it. |
| 0:20-0:50 | Live S2a, cooperative agents, x5; Grafana "5G core" beside it | The coordinator asks the questions with the most information first (FIPA-ACL), the vendors answer with evidence, the root cause is found and fixed. |
| 0:50-1:30 | `/replay?a=S3.jsonl` x10: "on its own" rollback before any alarm; KPI drop; storm; diagnosis F6 | Without institutions, the strategic core vendor's private monitoring sees its bad build; a rollback restores it and destroys the evidence, and the resulting storm is diagnosed instead. Nobody is accountable. |
| 1:30-2:10 | `/replay?a=S3.jsonl&b=S4.jsonl` x10, then "show ground truth" | Same incident with norms N1-N3 and negotiated fixes: the answer is verified against the evidence register, the core proposes a fix, the others object to the predicted storm, the core scales out instead. |
| 2:10-3:00 | Live S2a, seed 302, variation, agents llm-core, regime coordinated: "deliberating" card, then the reasoning; then regime both | The core vendor's decisions taken by a language model, given its company's costs, the norms and its own estimates. Unverified, it lies, twice and consistently, and points at the dependency vendors: a storm is diagnosed. Under verification (N2) it tells the truth and proposes the fix that harms nobody. |
| 3:00-3:30 | Live S4, "you play: core", x5; answer card, choose "lie, attach the evidence" | A visitor can take any vendor's seat. Lying under N2: the norm monitor re-extracts the feature from the evidence and the vendor is sanctioned. (Fallback: `S4-core-lies.jsonl`.) |
| 3:30-3:50 | Table 1 (`results/paper/tab-results.tex`) and a P2 round showing "learned from N runs" | Thirty seeded variations per regime, utility and LLM vendor: norms alone give accountability but not service, coordination alone neither truth nor service, both recover the cooperative outcome. |
| 3:50-4:00 | Architecture slide | Open testbed: every run is seeded, recorded and replayable. |

## Checks before recording

- Replays start at the scenario start and end after the RCA report.
- RCA reports and LLM deliberations come from the model or the cache
  (`source: model` or `cache`), not the template.
- Ground truth is off at the start of each replay segment.
