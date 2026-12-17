# dashboard

NiceGUI user interface (v0.9.0, ADR-0010) on http://localhost:8080.

- **Live** (`/`): choose scenario, agents preset, norms/remediation regime,
  the domain you play and the speed; start, pause, resume. Panels: network
  topology (health, alarms), service KPIs, incident (tier-1 symptoms, belief
  after each question, questions and answers with evidence and N2 checks),
  agent conversation, remediation (P2 rounds, objections, own actions), norms
  and accountability, RCA report. When you play a domain, its decisions appear
  as cards with the options and the agent's own choice; the simulation waits.
- **Replay** (`/replay`): one recording, or two side by side; play at x1-x60,
  seek with the slider. `/replay?a=S3.jsonl&b=S4.jsonl&at=end` opens S3 and
  S4 at their end.
- "show ground truth" reveals the injected faults and whether the diagnosis
  is right.

Configuration: `config/default.yaml`, `DASH_*` variables
(`DASH_GAME_MASTER_URL`, `DASH_PORT`, `DASH_GRAFANA_URL`).

```bash
uv run dashboard     # needs the game master on DASH_GAME_MASTER_URL
```
