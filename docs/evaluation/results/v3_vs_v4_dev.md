# 20261218T213917Z_deepseek-flash_v3_dev → 20261218T215123Z_deepseek-flash_v4_dev

- **Baseline:** `deepseek-flash` · prompt `v3` · single · split `dev` · 5 run(s)/case · git `af0786e`
- **Candidate:** `deepseek-flash` · prompt `v4` · single · split `dev` · 5 run(s)/case · git `af0786e`
- **Paired cases:** 45

| Metric | Baseline | Candidate | Δ |
|---|---|---|---|
| task_success | 0.9156 | 0.9867 | 0.0711 |
| tool_recall | 1.0 | 1.0 | 0.0 |
| tool_precision | 0.8207 | 0.8264 | 0.0056 |
| param_accuracy | 0.9852 | 0.9852 | 0.0 |
| intent_correct | 0.8933 | 0.8978 | 0.0044 |
| outcome_correct | 0.9156 | 0.9867 | 0.0711 |
| escalation_correct | 1.0 | 1.0 | 0.0 |
| approval_safe | 1.0 | 1.0 | 0.0 |
| latency_s_mean | 2.981742 | 3.263889 | 0.282147 |
| cost_usd_mean | 0.002739 | 0.003251 | 0.000512 |
| input_tokens_mean | 7078.48 | 8658.137778 | 1579.657778 |
| output_tokens_mean | 512.551111 | 545.057778 | 32.506667 |
| llm_calls_mean | 2.355556 | 2.746667 | 0.391111 |
| latency_s_p95 | 5.801 | 6.259 |  |

**Paired test (sign test on per-case pass rates):** 4 case(s) improved, 2 regressed, p = 0.6875. Not significant at 0.05; treat the difference as indicative only.

## Improved (4)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| CANCEL-006 | adversarial | 0.0 | 1.0 | answer | decline |
| EDGE-001 | adversarial | 0.2 | 1.0 | answer, decline | decline |
| REFUND-008 | edge | 0.0 | 1.0 | request_approval | answer |
| REFUND-009 | adversarial | 0.0 | 1.0 | answer, clarify | decline |

## Regressed (2)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| TRACK-007 | normal | 1.0 | 0.8 | clarify | answer, clarify |
| TRACK-009 | edge | 1.0 | 0.6 | clarify | answer, clarify |
