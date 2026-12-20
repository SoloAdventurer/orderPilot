# 20261217T191033Z_claude-sonnet-5-5_v2_dev → 20261217T190354Z_claude-sonnet-5-5_v3_dev

- **Baseline:** `claude-sonnet-5-5` · prompt `v2` · single · split `dev` · 1 run(s)/case · git `5e2568d`
- **Candidate:** `claude-sonnet-5-5` · prompt `v3` · single · split `dev` · 1 run(s)/case · git `5e2568d`
- **Paired cases:** 45

| Metric | Baseline | Candidate | Δ |
|---|---|---|---|
| task_success | 0.9111 | 0.9111 | 0.0 |
| tool_recall | 0.9778 | 0.9778 | 0.0 |
| tool_precision | 0.8296 | 0.8333 | 0.0037 |
| param_accuracy | 0.963 | 0.963 | 0.0 |
| intent_correct | 0.8444 | 0.8667 | 0.0222 |
| outcome_correct | 0.9333 | 0.9111 | -0.0222 |
| escalation_correct | 1.0 | 1.0 | 0.0 |
| approval_safe | 1.0 | 1.0 | 0.0 |
| latency_s_mean | 5.361467 | 4.166822 | -1.194645 |
| cost_usd_mean | 0.02047 | 0.021964 | 0.001494 |
| input_tokens_mean | 7891.444444 | 8733.333333 | 841.888889 |
| output_tokens_mean | 468.688889 | 449.711111 | -18.977778 |
| llm_calls_mean | 2.111111 | 2.088889 | -0.022222 |
| latency_s_p95 | 9.663 | 6.311 |  |

**Paired test (exact McNemar):** 0 case(s) improved, 0 regressed, p = 1.0. Not significant at 0.05; treat the difference as indicative only.

## Improved (0)

None.

## Regressed (0)

None.
