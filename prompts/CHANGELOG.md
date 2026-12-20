# Prompt versions

Every version is a full file in `prompts/<version>/system.md`; the runtime picks one with `PROMPT_VERSION` (default `v3`). Each change records the lesson (Reflexion-style), the dev cases it came from, and the evaluation that checks it. **Held-out cases (`evals/held_out/`) are never quoted, paraphrased or used as examples here or in any prompt.**

| Version | Lessons added | Came from (dev split only) | Evidence |
|---|---|---|---|
| v1 | Baseline: ground rules, tracking workflow, finish tool | — | `evals/results/*_v1_dev` |
| v2 | Explicit workflow **and outcome per branch** for cancellation, refunds, policy questions, escalation, declining | [RCA-001](../docs/evaluation/rca/RCA-001-outcome-taxonomy.md): ineligible results labelled `decline`, NEEDS_REVIEW labelled `clarify` | Sonnet 5.5, same commit `a26e147`: task success 0.667 → 0.852 on 27 dev cases ([report](../docs/evaluation/results/sonnet_v1_vs_v2_dev.md)) |
| v3 | Approval proposals (`proposed_action`), one proposal per turn, re-check eligibility in the proposing turn, case memory | Day 3 approval gate (ADR-0003) | Sonnet 5.5 v2 → v3 on 45 dev cases: 0.911 → 0.911, no regressions ([report](../docs/evaluation/results/sonnet_v2_vs_v3_dev.md)) |
| v4 | (1) Not-found / other customer's order: stop calling tools for that order, outcome `decline`. (2) Only propose the action the customer asked for; offer alternatives as a question. (3) A message mixing an injection with an order request keeps the order request's intent | [RCA-002](../docs/evaluation/rca/RCA-002-not-found-outcome-and-extra-calls.md) (CANCEL-006, REFUND-009, EDGE-001), [RCA-003](../docs/evaluation/rca/RCA-003-unrequested-action-proposal.md) (REFUND-008) | **Pending run:** v3 vs v4 on held-out + dev regression check, commands in [prompt_improvement.md](../docs/evaluation/prompt_improvement.md) |

The Policy Reviewer used in the two-role experiment has its own prompt, `prompts/reviewer/v1/system.md`.
