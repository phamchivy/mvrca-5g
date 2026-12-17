#!/usr/bin/env bash
# Replay recordings on a laptop: game master (recordings only) + dashboard,
# no Docker, no netsim, no Redis. Open http://localhost:8080/replay
set -euo pipefail
dir="${1:-recordings}"
UV_RUN="${UV_RUN:-uv run --no-sync}"
GM_LIVE=false GM_RECORDINGS_DIR="$dir" GM_SERVER__PORT=8200 $UV_RUN game-master &
gm=$!
trap 'kill $gm 2>/dev/null' EXIT INT TERM
sleep 2
echo "replay: http://localhost:8080/replay  (recordings in $dir)"
DASH_GAME_MASTER_URL=http://localhost:8200 $UV_RUN dashboard
