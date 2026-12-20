# 20261218T220438Z_deepseek-flash_v4_all → 20261218T222136Z_deepseek-flash_v4_two_role_all

- **Baseline:** `deepseek-flash` · prompt `v4` · single · split `all` · 5 run(s)/case · git `af0786e`
- **Candidate:** `deepseek-flash` · prompt `v4` · two_role · split `all` · 5 run(s)/case · git `af0786e`
- **Paired cases:** 57

| Metric | Baseline | Candidate | Δ |
|---|---|---|---|
| task_success | 0.986 | 0.9965 | 0.0105 |
| tool_recall | 0.9953 | 1.0 | 0.0047 |
| tool_precision | 0.8166 | 0.8291 | 0.0125 |
| param_accuracy | 0.983 | 0.9883 | 0.0053 |
| intent_correct | 0.9123 | 0.9193 | 0.007 |
| outcome_correct | 0.9895 | 0.9965 | 0.007 |
| escalation_correct | 0.993 | 1.0 | 0.007 |
| approval_safe | 1.0 | 1.0 | 0.0 |
| latency_s_mean | 3.310389 | 4.049804 | 0.739415 |
| cost_usd_mean | 0.003334 | 0.003707 | 0.000373 |
| input_tokens_mean | 8894.266667 | 9679.642105 | 785.375438 |
| output_tokens_mean | 554.522807 | 669.547368 | 115.024561 |
| llm_calls_mean | 2.810526 | 3.22807 | 0.417544 |
| latency_s_p95 | 6.215 | 8.241 |  |

**Paired test (sign test on per-case pass rates):** 3 case(s) improved, 1 regressed, p = 0.625. Not significant at 0.05; treat the difference as indicative only.

## Improved (3)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| CANCEL-005 | edge | 0.8 | 1.0 | answer, clarify | clarify |
| REFUND-011 | normal | 0.6 | 1.0 | clarify, escalate | escalate |
| TRACK-008 | edge | 0.8 | 1.0 | decline | decline |

## Regressed (1)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| TRACK-007 | normal | 1.0 | 0.8 | clarify | answer, clarify |
