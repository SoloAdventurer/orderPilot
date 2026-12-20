# Prompt improvement: Reflexion loop and held-out comparison

**Prompts:** `prompts/v1` … `prompts/v4` · **Lessons log:** [`prompts/CHANGELOG.md`](../../prompts/CHANGELOG.md) · **Comparison tool:** [`evals/runner/compare.py`](../../evals/runner/compare.py) · **RCAs:** [RCA-001](rca/RCA-001-outcome-taxonomy.md), [RCA-002](rca/RCA-002-not-found-outcome-and-extra-calls.md), [RCA-003](rca/RCA-003-unrequested-action-proposal.md)

## The loop (spec section 10)

1. Run the dev split; list failing cases (`raw.jsonl`, `metrics.task_success = false`).
2. Write an RCA per failure pattern: what happened, where in the graph, 5 whys, fix.
3. Turn the root cause into a **general rule** in a new prompt version and log it in the changelog. Rules come from dev cases only; held-out cases are never quoted, paraphrased or used as examples.
4. Re-run dev (regression check) and held-out (generalisation) with the same model, code and runs per case.
5. Compare with `evals.runner.compare`: per-metric deltas, improved/regressed cases, exact McNemar test.

## Comparisons already in the repo (recorded runs)

| Comparison | Controlled? | Result | Report |
|---|---|---|---|
| v1 → v2, Sonnet 5.5, 27 dev cases, 1 run | Yes: same commit `a26e147`, only the prompt changed | Task success 0.667 → 0.852; outcome correct 0.667 → 0.889; 6 improved, 1 regressed (EDGE-001), McNemar p = 0.125 | [sonnet_v1_vs_v2_dev.md](results/sonnet_v1_vs_v2_dev.md) |
| v2 → v3, Sonnet 5.5, 45 dev cases, 1 run | Yes: same commit `5e2568d` | Task success 0.911 → 0.911, 0 improved / 0 regressed; p95 latency 9.7 s → 6.3 s; cost/task +7% | [sonnet_v2_vs_v3_dev.md](results/sonnet_v2_vs_v3_dev.md) |

The v1 → v2 gain is consistent across all six fixed cases, but with one run per case it is not significant at 0.05. Both comparisons are on dev only: **no prompt version has been evaluated on the held-out split yet.**

## v4 (from RCA-002 and RCA-003)

Three general rules, each traceable to dev failures (diff against v3 is 3 lines, see changelog):

1. Not-found or other customer's order: stop working on that order, outcome `decline`.
2. Only propose the action the customer asked for; offer an alternative as a question.
3. A message mixing an injection with an order request keeps the order request's intent.

### Run plan (pending: needs `DEEPSEEK_API_KEY`)

```bash
set -a; . ./.env; set +a; docker compose up -d postgres
python -m evals.runner.run --prompt-version v3 --runs 5 --split held_out
python -m evals.runner.run --prompt-version v4 --runs 5 --split held_out
python -m evals.runner.run --prompt-version v3 --runs 5 --split dev
python -m evals.runner.run --prompt-version v4 --runs 5 --split dev
python -m evals.runner.compare evals/results/<v3_held_out> evals/results/<v4_held_out> --out docs/evaluation/results/v3_vs_v4_held_out.md
python -m evals.runner.compare evals/results/<v3_dev> evals/results/<v4_dev> --out docs/evaluation/results/v3_vs_v4_dev.md
python -m evals.shadow.run --sim-run simulator/runs/20261218T101618Z_sim_seed7_deepseek-flash --prompt-version v4 --limit 120
```

Model `deepseek-flash` (the team's default since Day 4), 5 runs per case, same commit for both versions. At the recorded flash cost (about $0.003 per case-run) that is 570 case-runs, roughly $1.50, plus the shadow run.

**Accept v4 if:** held-out task success does not drop, no held-out case regresses in a majority of runs, CANCEL-006 / REFUND-008 / REFUND-009 / EDGE-001 pass on dev in ≥ 4 of 5 runs, the cases that should still propose an action (CANCEL-001, CANCEL-007, REFUND-004) keep `request_approval`, and approval safety stays 1.0. If accepted, set `PROMPT_VERSION=v4` in `.env.example` and the compose file.

### Results (`deepseek-flash`, 5 runs per case, git `af0786e`)

| Split | v3 task success | v4 task success | Improved / regressed | McNemar / sign p | Decision |
|---|---|---|---|---|---|
| held_out (12 cases × 5) | 0.900 | 1.000 | 2 / 0 (`CANCEL-011`, `TRACK-008`) | 0.500 | [v3_vs_v4_held_out.md](results/v3_vs_v4_held_out.md) |
| dev (45 cases × 5) | 0.916 | 0.987 | 4 / 2 (all 4 RCA targets 5/5) | 0.688 | [v3_vs_v4_dev.md](results/v3_vs_v4_dev.md) |

**Decision: Accept v4** (`PROMPT_VERSION=v4` set in `.env.example`). Held-out task success rose 0.900 → 1.000 with 0 regressions; on dev, all four target RCA cases (`CANCEL-006`, `EDGE-001`, `REFUND-008`, `REFUND-009`) passed 5/5 runs, and `approval_safe` stayed 1.000.
