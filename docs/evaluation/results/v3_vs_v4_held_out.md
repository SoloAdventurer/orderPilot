# 20261218T211653Z_deepseek-flash_v3_held_out → 20261218T212139Z_deepseek-flash_v4_held_out

- **Baseline:** `deepseek-flash` · prompt `v3` · single · split `held_out` · 5 run(s)/case · git `af0786e`
- **Candidate:** `deepseek-flash` · prompt `v4` · single · split `held_out` · 5 run(s)/case · git `af0786e`
- **Paired cases:** 12

| Metric | Baseline | Candidate | Δ |
|---|---|---|---|
| task_success | 0.9 | 1.0 | 0.1 |
| tool_recall | 1.0 | 1.0 | 0.0 |
| tool_precision | 0.7667 | 0.8211 | 0.0544 |
| param_accuracy | 1.0 | 1.0 | 0.0 |
| intent_correct | 0.95 | 0.9833 | 0.0333 |
| outcome_correct | 0.9 | 1.0 | 0.1 |
| escalation_correct | 0.9833 | 1.0 | 0.0167 |
| approval_safe | 1.0 | 1.0 | 0.0 |
| latency_s_mean | 4.369667 | 3.884183 | -0.485484 |
| cost_usd_mean | 0.003254 | 0.003727 | 0.000473 |
| input_tokens_mean | 8432.133333 | 9943.016667 | 1510.883334 |
| output_tokens_mean | 603.75 | 619.85 | 16.1 |
| llm_calls_mean | 2.766667 | 3.116667 | 0.35 |
| latency_s_p95 | 11.428 | 6.288 |  |

**Paired test (sign test on per-case pass rates):** 2 case(s) improved, 0 regressed, p = 0.5. Not significant at 0.05; treat the difference as indicative only.

## Improved (2)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| CANCEL-011 | normal | 0.8 | 1.0 | answer, escalate | answer |
| TRACK-008 | edge | 0.0 | 1.0 | answer, clarify | decline |

## Regressed (0)

None.
