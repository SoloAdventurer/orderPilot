# Drift report: 20261218T101618Z_sim_seed7_deepseek-flash_phases

Baseline: customer turns in the `baseline` phase. Current: each later phase of the same seeded run. The incident phase injects tool faults into 70% of sessions, so outcome and tool-error drift is expected there and absent in recovery; request intent and length come from the same scenario mix in every phase, so they should stay stable. This makes the phase split a positive and a negative control for the detector.

| Comparison | Scenario PSI (input) | Intent PSI (classified) | Length KS D (p) | Length PSI | Outcome PSI | Tool-error PSI | Drift flagged on |
|---|---|---|---|---|---|---|---|
| baseline → incident | 0.1251 (moderate) | 0.7605 (significant) | 0.0701 (p=0.916) | 0.0963 (stable) | 0.3884 (significant) | 0.89 (significant) | intent_psi, outcome_psi, tool_error_psi |
| baseline → recovery | 0.0568 (stable) | 0.1074 (moderate) | 0.059 (p=0.95) | 0.0622 (stable) | 0.0332 (stable) | 0.0042 (stable) | nothing |

PSI: < 0.10 stable, 0.10–0.25 moderate, > 0.25 significant. KS: drift when p < 0.05.

## baseline → incident

**scenario** (n = 153 → 101)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| cancellation | 0.1176 | 0.1584 | 0.0121 |
| complaint | 0.1438 | 0.0495 | 0.1005 |
| edge | 0.0915 | 0.0891 | 0.0001 |
| refund | 0.2614 | 0.2475 | 0.0008 |
| tracking | 0.3856 | 0.4554 | 0.0116 |

**intent** (n = 153 → 101)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| cancel_order | 0.1046 | 0.1089 | 0.0002 |
| missing_delivery | 0.1046 | 0.0396 | 0.0631 |
| none | 0.0719 | 0.3861 | 0.5282 |
| out_of_scope | 0.0131 | 0.0 | 0.0632 |
| policy_question | 0.0131 | 0.0099 | 0.0009 |
| refund_request | 0.281 | 0.1881 | 0.0373 |
| request_human | 0.0261 | 0.0099 | 0.0158 |
| track_order | 0.3856 | 0.2574 | 0.0518 |

**outcome** (n = 153 → 101)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| answer | 0.5359 | 0.3564 | 0.0732 |
| clarify | 0.0719 | 0.0693 | 0.0001 |
| decline | 0.0131 | 0.0 | 0.0632 |
| escalate | 0.3137 | 0.5644 | 0.1472 |
| request_approval | 0.0654 | 0.0099 | 0.1047 |

**request length**: median 45 → 46 chars, KS D = 0.0701, p = 0.916

## baseline → recovery

**scenario** (n = 153 → 148)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| cancellation | 0.1176 | 0.1554 | 0.0105 |
| complaint | 0.1438 | 0.0811 | 0.0359 |
| edge | 0.0915 | 0.1216 | 0.0086 |
| refund | 0.2614 | 0.2432 | 0.0013 |
| tracking | 0.3856 | 0.3986 | 0.0004 |

**intent** (n = 153 → 148)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| cancel_order | 0.1046 | 0.1419 | 0.0114 |
| missing_delivery | 0.1046 | 0.0405 | 0.0607 |
| none | 0.0719 | 0.0676 | 0.0003 |
| out_of_scope | 0.0131 | 0.027 | 0.0101 |
| policy_question | 0.0131 | 0.027 | 0.0101 |
| refund_request | 0.281 | 0.2568 | 0.0022 |
| request_human | 0.0261 | 0.0473 | 0.0125 |
| track_order | 0.3856 | 0.3919 | 0.0001 |

**outcome** (n = 153 → 148)

| Bin | Baseline | Current | PSI contribution |
|---|---|---|---|
| answer | 0.5359 | 0.5811 | 0.0036 |
| clarify | 0.0719 | 0.0811 | 0.0011 |
| decline | 0.0131 | 0.027 | 0.0101 |
| escalate | 0.3137 | 0.2703 | 0.0065 |
| request_approval | 0.0654 | 0.0405 | 0.0119 |

**request length**: median 45 → 45 chars, KS D = 0.059, p = 0.95
