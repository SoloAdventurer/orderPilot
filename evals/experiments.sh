#!/usr/bin/env bash
# Every experiment in docs/evaluation/ that needs an LLM API key, in order.
# Prereqs: `set -a; . ./.env; set +a` (DEEPSEEK_API_KEY, and ANTHROPIC_API_KEY for the judge),
#          `docker compose up -d postgres`. Don't run the traffic simulator at the same time (both reseed the DB).
# Usage:   bash evals/experiments.sh            # everything
#          bash evals/experiments.sh prompts    # one block: prompts | multi_agent | shadow | judge
set -euo pipefail
cd "$(dirname "$0")/.."

MODEL="${MODEL:-deepseek-flash}"
RUNS="${RUNS:-5}"
JUDGE_MODEL="${JUDGE_MODEL:-claude-sonnet-5-5}"
SIM_RUN="${SIM_RUN:-simulator/runs/20261218T101618Z_sim_seed7_deepseek-flash}"
OUT=docs/evaluation/results
mkdir -p "$OUT"

latest() { ls -d evals/results/*_"$1" 2>/dev/null | sort | tail -1; }  # newest run dir ending in $1

prompts() {
  for split in held_out dev; do
    python -m evals.runner.run --model "$MODEL" --prompt-version v3 --runs "$RUNS" --split "$split"
    python -m evals.runner.run --model "$MODEL" --prompt-version v4 --runs "$RUNS" --split "$split"
    python -m evals.runner.compare "$(latest "${MODEL}_v3_${split}")" "$(latest "${MODEL}_v4_${split}")" \
      --out "$OUT/v3_vs_v4_${split}.md"
  done
}

multi_agent() {
  python -m evals.runner.run --model "$MODEL" --prompt-version v4 --runs "$RUNS" --split all --architecture single
  python -m evals.runner.run --model "$MODEL" --prompt-version v4 --runs "$RUNS" --split all --architecture two_role
  python -m evals.runner.compare "$(latest "${MODEL}_v4_all")" "$(latest "${MODEL}_v4_two_role_all")" \
    --out "$OUT/single_vs_two_role.md"
}

shadow() {
  python -m evals.shadow.run --sim-run "$SIM_RUN" --model "$MODEL" --prompt-version v4 --limit 120
  python -m evals.shadow.run --sim-run "$SIM_RUN" --model "$MODEL" --prompt-version v4 --architecture two_role --limit 120
}

judge() {
  python -m evals.judge.judge --model "$JUDGE_MODEL"
  if grep -q "correct\|incorrect" evals/human_eval/labels/rater_*.csv 2>/dev/null; then
    python -m evals.judge.kappa
  else
    echo "Judge labels saved. Kappa needs the human rater CSVs filled in first (docs/evaluation/human_evaluation.md)."
  fi
}

if [ $# -eq 0 ]; then prompts; multi_agent; shadow; judge; else "$@"; fi
