# Evaluation, experiments and evidence (Ali)

Status of each deliverable. **Measured** = numbers computed from data saved in this repo. **Ready** = code and tests done, the run needs an LLM API key (`set -a; . ./.env; set +a`) or human labels. Every number states its model, prompt version, case set and run count.

| Task | Status | Evidence | Headline |
|---|---|---|---|
| Human evaluation | **Measured** (`rater_ali` + `rater_m1`; `m2` optional) | [human_evaluation.md](human_evaluation.md), `evals/human_eval/` | 50 blind items labeled by Ali & Mazen (human κ = 1.0, hallucination rate 14.0%), plus 2 LLM judges |
| Cohen's kappa | **Measured** (`20261218T234112Z_kappa`) | `evals/judge/kappa.py`, `evals/judge/judge.py` | Resolution κ: `0.289` (`claude-opus-5-5`) / `0.253` (`deepseek-v4-pro`); Grounded κ: `0.000` / `0.226` (below 0.6; `disagreements.md` ready) |
| Three RCAs | **Done** | [RCA-001](rca/RCA-001-outcome-taxonomy.md) · [RCA-002](rca/RCA-002-not-found-outcome-and-extra-calls.md) · [RCA-003](rca/RCA-003-unrequested-action-proposal.md) | RCA-001 fixed and verified (Sonnet 5.5: 0.667 → 0.852); RCA-002/003 fixed and verified in v4 (all 4 target cases 5/5 on dev) |
| Prompt improvement | **Measured** (v4 accepted) | [prompt_improvement.md](prompt_improvement.md), [`prompts/CHANGELOG.md`](../../prompts/CHANGELOG.md), `evals/runner/compare.py` | `deepseek-flash` 5 runs: held-out `0.900 → 1.000` (0 regressions), dev `0.916 → 0.987` (`PROMPT_VERSION=v4` set) |
| Drift detection | **Measured** | [drift.md](drift.md), `evals/drift/drift.py` | Fires on the incident phase (tool-error PSI 0.89, outcome 0.39), quiet in recovery (all ≤ 0.11); eval set vs traffic: scenario PSI 0.39 |
| Shadow mode | **Measured** | [shadow_mode.md](shadow_mode.md), `evals/shadow/run.py` | 120 simulator sessions (152 turns): `v4` single 94.1% agreement, `v4` two_role 93.4%, **0** side-effect violations |
| Multi-agent experiment | **Measured** (keep `single`) | [multi_agent.md](multi_agent.md), `app/agent/two_role.py` | `deepseek-flash` v4, 57 cases × 5 runs: `single` 0.9860 vs `two_role` 0.9965 (+1.05 pp, p = 0.625, p95 +32.6%) → keep `single` |
| Trace-to-evaluation | **Measured** | [trace_to_eval.md](trace_to_eval.md), `evals/trace_export/export.py` | 16 draft cases from 32 failing turns of the 320-session simulator run, each with its trace ID |

## Run everything that needs an API key

[`evals/experiments.sh`](../../evals/experiments.sh) runs, in order: v3 and v4 on held-out and dev (5 runs each), the comparisons, the single vs two-role ablation, the shadow run on simulator traffic, and the LLM judge. Afterwards, fill the result tables in the pages above from the generated reports. About $3–4 on `deepseek-flash`, plus the judge.

## Tests (no API key; Postgres for some)

```bash
pytest -q tests/test_two_role.py tests/test_kappa_judge.py tests/test_compare_drift.py tests/test_shadow.py tests/test_trace_export.py
```

31 tests: kappa against a textbook value, PSI/KS against hand-computed and synthetic shifts, the McNemar p-value, reviewer routing and fail-open, shadow writes nothing, trace drafts are valid cases with DB-derived expectations.

## Files owned

`evals/judge/`, `evals/human_eval/`, `evals/drift/`, `evals/shadow/`, `evals/trace_export/`, `evals/drafts/`, `evals/runner/compare.py`, `evals/runner/run.py` (architecture flag, evidence capture), `prompts/v4/`, `prompts/reviewer/`, `prompts/CHANGELOG.md`, `app/agent/two_role.py` (+ small opt-in hooks in `graph.py`, `runtime.py`, `state.py`, `interface.py`, `config.py`), `docs/evaluation/`.
