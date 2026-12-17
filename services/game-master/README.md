# game-master

Session control, recordings and human take-over (v0.9.0, ADR-0010).
REST API on :8200 (`/docs`), consumed by the dashboard.

- **Sessions:** `POST /v1/session/start` with `scenario`, optional `seed`,
  `agents` preset, `regime` preset (`configs/modes/default.yaml`), `players`
  (domains played by people) and `speed`; `POST /v1/control/{pause,resume}`,
  `POST /v1/control/speed`.
- **Live view:** every scenario start on netsim opens a session; all bus
  messages are kept (`GET /v1/live/events?since=N`) and written to
  `recordings/<time>-<scenario>-live.jsonl`.
- **Player:** decision requests of played domains are listed at
  `GET /v1/decisions` and answered with `POST /v1/decisions/{id}`
  (`{"choice": "truth"}`). The simulation is paused while one is pending.
- **Replay:** `GET /v1/recordings`, `GET /v1/recordings/{name}`.

Configuration: `config/default.yaml`, `GM_*` variables (`GM_NETSIM_URL`,
`GM_BUS__BACKEND`, `GM_RECORDINGS_DIR`, `GM_PAUSE_ON_DECISION`, `GM_LIVE`).

```bash
uv run game-master                                 # live, needs netsim and Redis
GM_LIVE=false GM_RECORDINGS_DIR=recordings uv run game-master   # replay only
```
