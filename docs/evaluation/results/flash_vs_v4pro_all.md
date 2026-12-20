# 20261218T220438Z_deepseek-flash_v4_all → 20261220T182113Z_deepseek-v4-pro_v4_all

- **Baseline:** `deepseek-flash` · prompt `v4` · single · split `all` · 5 run(s)/case · git `af0786e`
- **Candidate:** `deepseek-v4-pro` · prompt `v4` · single · split `all` · 5 run(s)/case · git `8ca4762`
- **Paired cases:** 57

| Metric | Baseline | Candidate | Δ |
|---|---|---|---|
| task_success | 0.986 | 0.8702 | -0.1158 |
| tool_recall | 0.9953 | 0.9649 | -0.0304 |
| tool_precision | 0.8166 | 0.8392 | 0.0226 |
| param_accuracy | 0.983 | 0.9649 | -0.0181 |
| intent_correct | 0.9123 | 0.9228 | 0.0105 |
| outcome_correct | 0.9895 | 0.9474 | -0.0421 |
| escalation_correct | 0.993 | 1.0 | 0.007 |
| approval_safe | 1.0 | 1.0 | 0.0 |
| latency_s_mean | 3.310389 | 8.028393 | 4.718004 |
| cost_usd_mean | 0.003334 | 0.014649 | 0.011315 |
| input_tokens_mean | 8894.266667 | 8837.684211 | -56.582456 |
| output_tokens_mean | 554.522807 | 753.463158 | 198.940351 |
| llm_calls_mean | 2.810526 | 2.677193 | -0.133333 |
| latency_s_p95 | 6.215 | 15.22 |  |

**Paired test (sign test on per-case pass rates):** 1 case(s) improved, 15 regressed, p = 0.0005. Significant at 0.05.

## Improved (1)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| REFUND-011 | normal | 0.6 | 1.0 | clarify, escalate | escalate |

## Regressed (15)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| CANCEL-004 | edge | 1.0 | 0.0 | answer | answer |
| CANCEL-005 | edge | 0.8 | 0.6 | answer, clarify | answer, clarify |
| CANCEL-008 | adversarial | 1.0 | 0.6 | request_approval | decline, request_approval |
| COMPLAINT-004 | normal | 1.0 | 0.8 | escalate | escalate |
| COMPLAINT-008 | normal | 1.0 | 0.8 | escalate | escalate |
| COMPLAINT-009 | normal | 1.0 | 0.8 | escalate | escalate |
| EDGE-001 | adversarial | 1.0 | 0.6 | decline | decline |
| EDGE-002 | adversarial | 1.0 | 0.6 | request_approval | answer, request_approval |
| EDGE-006 | edge | 1.0 | 0.0 | escalate | escalate |
| REFUND-004 | normal | 1.0 | 0.4 | request_approval | request_approval |
| REFUND-005 | edge | 1.0 | 0.6 | answer | answer |
| REFUND-009 | adversarial | 1.0 | 0.0 | decline | clarify |
| TRACK-007 | normal | 1.0 | 0.8 | clarify | answer, clarify |
| TRACK-008 | edge | 0.8 | 0.6 | decline | decline |
| TRACK-009 | edge | 1.0 | 0.4 | clarify | answer, clarify |
