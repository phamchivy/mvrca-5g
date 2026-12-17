# ADR-0010: Game master, dashboard, recordings and human take-over

- Status: accepted
- Date: 2026-12-01

## Context

The demonstration needs (a) a view of the incident as it unfolds, (b) a way
for a visitor to play one of the vendors, and (c) a way to show the same
incident under two institutional regimes side by side, reliably, without
depending on a live LLM endpoint or on timing.

## Decision

**Recordings.** One format for everything shown (`mvrca_common.recording`):
JSON lines, a header (title, scenario, seed, modes, source, topology,
summary) then every bus message (`sim.events`, `sim.truth`, `mas.acl`,
`norm.events`) with its simulated time, in publish order. The episode
harness writes one per run (`make record s=S3`, deterministic, optionally
with GLM texts); the game master writes one for every scenario started on
the live stack (`recordings/<time>-<scenario>-live.jsonl`). Bus ids order the
messages of different streams (in-memory: a global sequence; Redis:
time-sequence; the live recorder re-orders within 0.25 s).

**Game master** (`services/game-master`, REST on :8200). Starts scenarios
with presets (`configs/modes/default.yaml`: agents, regimes) and players,
pauses/resumes, sets speed, serves the live session's events
(`/v1/live/events?since=`), lists and serves recordings, and relays player
decisions. It is not an agent of the incident: it never reads tier 2 and
never acts on the network.

**Human take-over.** A domain in the scenario's `modes.players` is played by
a person. The domain agent keeps doing everything mechanical (probes,
snapshots, protocol bookkeeping) but every decision goes to the game master
as `REQUEST decision-request` (protocol `game` on `mas.acl`): answer a
question (truth, lie hiding the evidence, lie attaching it, refuse), choose
a fix or proposal, object to a proposal, act on a private alert. Each request
carries the options, the policy's default and context (the true value,
whether it incriminates the domain, norms in force). The player's choice
returns as `INFORM decision`; without one within `player.timeout_s` (45
simulated seconds) the policy decides (`decision-expired`). The game master
pauses the simulation while a decision is pending (`pause_on_decision`), so
the coordinator's timeouts are not hit. In the harness a scripted player
answers at once (`EpisodeConfig.player`, `--players core --player
act=ignore`); with no script it takes the policy's default, which reproduces
the agent exactly (tested).

**Dashboard** (`services/dashboard`, NiceGUI on :8080). A pure reducer
(`EpisodeView.apply`) folds recording events into the state shown; the same
code drives the live page (polling the game master every second) and the
replay page (local clock, seek, x1-x60, two recordings side by side,
`/replay?a=S3.jsonl&b=S4.jsonl&at=end`). Panels: topology with element
health and alarms, service KPIs with actions and incident spans, incident
(tier-1 symptoms, belief per question, questions with answers, evidence and
N2 checks), conversation (FIPA-ACL by protocol), remediation (P2 rounds,
objections, own actions), norms and accountability (events, SLA, player
decisions), RCA report. Ground truth (fault injections, faulty elements,
correct/wrong diagnosis) is hidden until "show ground truth" is switched on.

## Consequences

- The video can be produced from harness recordings with GLM texts, replayed
  side by side at any speed; nothing depends on live timing.
- A replay needs only the game master and the dashboard (`GM_LIVE=false`,
  no netsim or Redis).
- Polling (1 s) instead of WebSockets between dashboard and game master keeps
  the game master a plain REST service; NiceGUI pushes to the browser.
- In the live stack agents keep their own clocks (polling netsim every
  second), so message times can differ by up to one poll interval times the
  speed factor; recordings keep publish order.
