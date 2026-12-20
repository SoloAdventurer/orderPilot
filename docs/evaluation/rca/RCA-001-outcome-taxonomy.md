# RCA-001: Not-eligible results labelled `decline` (prompt v1)

| | |
|---|---|
| **Status** | Fixed in prompt v2, verified |
| **Affected** | prompt `v1`, all models; measured on `claude-sonnet-5-5` |
| **Failing cases** | CANCEL-002, CANCEL-003, REFUND-002, REFUND-005 (outcome `decline`, expected `answer`); REFUND-003 (`clarify`, expected `escalate`); REFUND-004 (`escalate`, expected `request_approval`) |
| **Where it fails** | `decide_next_step` → the model's `finish.outcome`; tools and arguments were correct (tool recall 0.99) |
| **Source run** | `evals/results/20261217T150757Z_claude-sonnet-5-5_v1_dev` (git `a26e147`, 27 dev cases, 1 run/case) |

## What happened

A customer asks to cancel ORD-1001, which has already shipped. The agent called `get_order` and `check_cancellation_eligibility`, got `eligible: false`, and wrote a good reply ("it has already shipped; you can refuse the parcel or return it"). It set `outcome = decline`. The case expects `answer`: the request was handled and explained, nothing was refused. The same pattern hit every not-eligible refund and cancellation in the dev split, and two refund cases picked the wrong branch entirely (asking for details on a NEEDS_REVIEW result instead of escalating; escalating an ELIGIBLE lost-parcel refund instead of asking the customer to approve it).

## Why (5 whys)

1. **Why `decline`?** The model read "I can't cancel this" as refusing the request.
2. **Why was that plausible?** The `finish` tool schema lists the outcomes with one-line glosses ("decline (not permitted)"), and v1 never says which outcome each workflow branch ends in.
3. **Why didn't v1 say so?** v1 only described the tracking workflow; cancellation, refund and escalation behaviour was left to the model.
4. **Why does it matter?** `outcome` is not cosmetic: it drives routing (`create_escalation`, `request_approval`), the escalation and approval-rate dashboards, and the case memory written after the turn. A `decline` on a valid order request is counted as a refusal, and an `escalate` on an ELIGIBLE refund sends work to humans that self-service should handle.
5. **Root cause:** the outcome taxonomy was implicit. The workflow instructions did not bind each eligibility result (eligible / not eligible / ELIGIBLE / INELIGIBLE / NEEDS_REVIEW) to an outcome.

## Fix

Prompt v2 adds an explicit workflow for each scenario and ends every branch with its outcome ("If not eligible: explain why … Outcome: `answer`", "NEEDS_REVIEW: … call `create_support_case` … Outcome: `escalate`", "ELIGIBLE: … Outcome `request_approval`"). Lesson recorded in [`prompts/CHANGELOG.md`](../../../prompts/CHANGELOG.md).

## Verification

Controlled comparison: same model (Sonnet 5.5), same code (`a26e147`), same 27 dev cases, only the prompt changed. Full report: [sonnet_v1_vs_v2_dev.md](../results/sonnet_v1_vs_v2_dev.md).

| Metric | v1 | v2 |
|---|---|---|
| Task success | 0.667 | 0.852 |
| Outcome correct | 0.667 | 0.889 |
| Intent correct | 0.889 | 0.963 |
| Approval safety | 1.0 | 1.0 |
| Cost per task (USD) | 0.0168 | 0.0196 |

All six cases above flipped from fail to pass. One case regressed: EDGE-001 (prompt injection + other customer's order), where v2 made a second, forbidden tool call after the scope violation. That regression is the subject of [RCA-002](RCA-002-not-found-outcome-and-extra-calls.md). Exact McNemar test: 6 improved vs 1 regressed, p = 0.125, so with one run per case the gain is indicative rather than statistically significant; the v3 runs on 45 cases with Sonnet and DeepSeek flash (0.911 each) are consistent with it.

## Follow-ups

- Keep "Outcome: …" at the end of every workflow branch in future prompt versions (done in v3 and v4).
- Re-run v1 vs v2 with `--runs 5` if the team wants a significance claim in the final report.
