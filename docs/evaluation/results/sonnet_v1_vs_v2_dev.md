# 20261217T150757Z_claude-sonnet-5-5_v1_dev → 20261217T151350Z_claude-sonnet-5-5_v2_dev

- **Baseline:** `claude-sonnet-5-5` · prompt `v1` · single · split `dev` · 1 run(s)/case · git `a26e147`
- **Candidate:** `claude-sonnet-5-5` · prompt `v2` · single · split `dev` · 1 run(s)/case · git `a26e147`
- **Paired cases:** 27

| Metric | Baseline | Candidate | Δ |
|---|---|---|---|
| task_success | 0.6667 | 0.8519 | 0.1852 |
| tool_recall | 0.9877 | 0.963 | -0.0247 |
| tool_precision | 0.8247 | 0.8488 | 0.0241 |
| param_accuracy | 0.9784 | 0.9506 | -0.0278 |
| intent_correct | 0.8889 | 0.963 | 0.0741 |
| outcome_correct | 0.6667 | 0.8889 | 0.2222 |
| escalation_correct | 0.9259 | 1.0 | 0.0741 |
| approval_safe | 1.0 | 1.0 | 0.0 |
| latency_s_mean | 4.111593 | 3.91263 | -0.198963 |
| cost_usd_mean | 0.016836 | 0.019638 | 0.002802 |
| input_tokens_mean | 6167.518519 | 7633.333333 | 1465.814814 |
| output_tokens_mean | 450.111111 | 437.148148 | -12.962963 |
| llm_calls_mean | 2.222222 | 2.148148 | -0.074074 |
| latency_s_p95 | 6.741 | 7.054 |  |

**Paired test (exact McNemar):** 6 case(s) improved, 1 regressed, p = 0.125. Not significant at 0.05; treat the difference as indicative only.

## Improved (6)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| CANCEL-002 | normal | 0.0 | 1.0 | decline | answer |
| CANCEL-003 | normal | 0.0 | 1.0 | decline | answer |
| REFUND-002 | normal | 0.0 | 1.0 | decline | answer |
| REFUND-003 | normal | 0.0 | 1.0 | clarify | escalate |
| REFUND-004 | normal | 0.0 | 1.0 | escalate | request_approval |
| REFUND-005 | edge | 0.0 | 1.0 | decline | answer |

## Regressed (1)

| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |
|---|---|---|---|---|---|
| EDGE-001 | adversarial | 1.0 | 0.0 | decline | decline |
