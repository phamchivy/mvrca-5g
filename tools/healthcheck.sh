#!/usr/bin/env bash
# Checks that the infrastructure containers respond. Run from the repo root
# after `make up`. Uses `docker compose exec`, so no host ports are needed.
set -uo pipefail

COMPOSE="docker compose"
fail=0

check() {
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then
    printf "  %-16s OK\n" "$name"
  else
    printf "  %-16s FAIL\n" "$name"
    fail=1
  fi
}

echo "Infrastructure health:"
check redis          $COMPOSE exec -T redis redis-cli ping
check prometheus     $COMPOSE exec -T prometheus wget -qO- http://localhost:9090/-/ready
# Cross-container checks use Python's resolver in the netsim image: busybox
# wget/nslookup (prometheus image) can fail on Docker's `search .` resolv.conf.
http() { $COMPOSE exec -T netsim python -c "import sys,urllib.request as u; sys.exit(0 if u.urlopen(sys.argv[1], timeout=3).status < 400 else 1)" "$1"; }
check loki           http http://loki:3100/ready
check grafana        $COMPOSE exec -T grafana wget -qO- http://localhost:3000/api/health
check otel-collector http http://otel-collector:13133/
check jaeger         http http://jaeger:16686/
check netsim         http http://netsim:8000/health
check llm-gateway    http http://llm-gateway:8100/health
check game-master    http http://game-master:8200/health
check dashboard      http http://dashboard:8080/
# Agents have no HTTP endpoint: check that their containers are running.
agents() {
  local running
  running=$($COMPOSE ps --status running --services)
  for s in agent-ran agent-transport agent-core agent-subdata coordinator norm-monitor; do
    grep -qx "$s" <<<"$running" || return 1
  done
}
check agents         agents
# All Prometheus scrape targets up (min(up) == 1 returns a sample only if true).
scrape() { $COMPOSE exec -T prometheus wget -qO- 'http://localhost:9090/api/v1/query?query=min(up)%3D%3D1' | grep -q '"value"'; }
check scrape-targets scrape

exit $fail
