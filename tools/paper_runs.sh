#!/usr/bin/env bash
# Every batch and recording of the paper and the demo video (v1.4.0).
#
#   make up-dev                                   # gateway on :8100 (cached mode)
#   make paper-runs llm=http://localhost:8100     # [llm_learn=1] [out=results/paper]
#
# Writes results/paper/{main,learn,robust-401,robust-501,llm[,llm-learn]},
# the LLM audits, Table 1 (tab-results.tex, paper-results.md), the demo
# recordings and data/llm-cache.sqlite (the answers to replay at home).
# Every step can be rerun: batches with LLM agents answer from the gateway
# cache, so a rerun after an interruption only asks the model what is new.
set -euo pipefail

LLM="${LLM:?set LLM=http://localhost:8100 (make paper-runs llm=URL)}"
OUT="${OUT:-results/paper}"
SEEDS="${SEEDS:-30}"
LLM_SEEDS="${LLM_SEEDS:-$SEEDS}"
LLM_LEARN="${LLM_LEARN:-0}"
UV_RUN="${UV_RUN:-uv run --no-sync}"

step() { printf '\n=== %s  %s\n' "$(date '+%H:%M:%S')" "$*"; }
batch() { $UV_RUN python tools/run_batch.py --out "$OUT" --regimes all --variation "$@"; }

step "gateway $LLM"
curl -fsS "$LLM/health" >/dev/null || { echo "llm-gateway not reachable at $LLM (make up-dev)"; exit 1; }
mkdir -p "$OUT"
{
  echo "version: $(cat VERSION) ($(git describe --tags --always --dirty 2>/dev/null || echo no-git))"
  echo "started: $(date -Iseconds)"
  echo "llm: $LLM"
  echo "seeds: $SEEDS, llm seeds: $LLM_SEEDS, llm learning: $LLM_LEARN"
} > "$OUT/MANIFEST.txt"

step "1/6 main: utility and cooperative agents, $SEEDS seeds"
batch --name main --seeds "$SEEDS"
step "2/6 learning"
batch --name learn --seeds "$SEEDS" --learn
step "3/6 robustness of learning: other seed ranges"
batch --name robust-401 --seeds "$SEEDS" --seed0 401 --learn
batch --name robust-501 --seeds "$SEEDS" --seed0 501 --learn
step "4/6 LLM core vendor, $LLM_SEEDS seeds (the long one)"
batch --name llm --seeds "$LLM_SEEDS" --agents llm-core --llm "$LLM"
if [ "$LLM_LEARN" = "1" ]; then
  step "4b/6 LLM core vendor with learning"
  batch --name llm-learn --seeds "$LLM_SEEDS" --agents llm-core --llm "$LLM" --learn
fi

step "5/6 audit of the LLM decisions"
audit_ok=1
for d in "$OUT/llm" "$OUT/llm-learn"; do
  [ -f "$d/deliberations.jsonl" ] || continue
  $UV_RUN python tools/llm_audit.py "$d" | tee "$d/audit.txt" || audit_ok=0
done

step "6/6 Table 1, demo recordings, LLM cache export"
$UV_RUN python tools/paper_table.py "$OUT"
make --no-print-directory demo-recordings llm="$LLM"
cache_ok=1
make --no-print-directory llm-cache-export || cache_ok=0
echo "finished: $(date -Iseconds)" >> "$OUT/MANIFEST.txt"

step "done"
echo "results:    $OUT (tab-results.tex, paper-results.md, */summary.md)"
echo "recordings: recordings/"
echo "LLM cache:  data/llm-cache.sqlite"
if [ "$cache_ok" = "0" ]; then
  echo "WARNING: cache export failed (Docker needs sudo?): run  sudo make llm-cache-export"
fi
if [ "$audit_ok" = "0" ]; then
  echo "WARNING: the LLM audit found fallbacks or suspected misreadings: read $OUT/llm/audit.txt"
fi
