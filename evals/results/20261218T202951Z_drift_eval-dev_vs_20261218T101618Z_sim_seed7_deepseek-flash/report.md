# Drift report: eval-dev_vs_20261218T101618Z_sim_seed7_deepseek-flash

Baseline: the eval cases' customer messages and **expected** intents (what the agent was tuned on). Current: every customer turn of the simulator run with the agent's **classified** intent (`none` when it did not call finish). Outcome and tool errors are not compared because the eval set has no fault mix.

| Comparison | Scenario PSI (input) | Intent PSI (classified) | Length KS D (p) | Length PSI | Outcome PSI | Tool-error PSI | Drift flagged on |
|---|---|---|---|---|---|---|---|
| eval dev (expected intents) → simulator, all phases | 0.3868 (significant) | 1.4038 (significant) | 0.2076 (p=0.0396) | 0.9616 (significant) | — | — | scenario_psi, intent_psi, length_ks, length_psi |

PSI: < 0.10 stable, 0.10–0.25 moderate, > 0.25 significant. KS: drift when p < 0.05.

## eval dev (expected intents) → simulator, all phases

**scenario** (n = 49 → 402)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| cancellation | 0.2449 | 0.1418 | 0.0563 |
| complaint | 0.1837 | 0.097 | 0.0553 |
| edge | 0.1837 | 0.102 | 0.0481 |
| refund | 0.2245 | 0.2512 | 0.003 |
| tracking | 0.1633 | 0.408 | 0.2241 |

**intent** (n = 49 → 402)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| cancel_order | 0.2857 | 0.1194 | 0.1451 |
| missing_delivery | 0.0408 | 0.0647 | 0.011 |
| none | 0.0 | 0.1493 | 1.0901 |
| out_of_scope | 0.0408 | 0.0149 | 0.026 |
| policy_question | 0.0204 | 0.0174 | 0.0005 |
| refund_request | 0.2653 | 0.2488 | 0.0011 |
| request_human | 0.102 | 0.0299 | 0.0887 |
| track_order | 0.2449 | 0.3557 | 0.0414 |

**request length**: median 41 → 45 chars, KS D = 0.2076, p = 0.0396
