# Shadow mode

**Code:** [`evals/shadow/run.py`](../../evals/shadow/run.py) · **Tests:** `tests/test_shadow.py` (5 tests, scripted LLM, real database)

A candidate (prompt version, model or architecture) answers **copies** of requests the primary configuration already handled. It can read order data, but it cannot change anything, and its answers never reach a customer. The comparison is offline.

## Guarantees (enforced by `shadow_sandbox`, checked by tests)

| Write path | In shadow mode |
|---|---|
| Approval record (`approvals.create`) | replaced: the proposal is captured as `would_request_approval`, nothing stored |
| Approve/reject decision | never sent: replay stops at the first `request_approval` turn |
| `request_cancellation`, `issue_simulated_refund` | handler replaced by a blocker that records a violation and refuses; `side_effect_violations` must be 0 |
| `create_support_case` (model or escalation node) | answered locally with a `CASE-shadow…` ID, nothing inserted |
| Case memory, audit events | not written (shadow traffic must not look like customer activity) |

`test_proposal_is_captured_but_not_stored` and `test_escalation_case_is_simulated` count rows in `approvals`, `support_cases`, `audit_events` and `case_memory` before and after: unchanged.

## Two sources of copied requests

1. **Simulator traffic** (copied production requests). Replays each session's customer messages in order and compares every turn's outcome and intent with what the primary recorded, keeping the primary's `correlation_id` so a divergence can be opened in Tempo. Faulted sessions are skipped by default so differences come from the candidate, not from injected faults.
   ```bash
   python -m evals.shadow.run --sim-run simulator/runs/20261218T101618Z_sim_seed7_deepseek-flash \
       --prompt-version v4 --phases baseline recovery --limit 120
   ```
2. **Eval cases.** Replays the cases of a saved primary run and scores the candidate with the same `score_case`, so the summary adds task success for both sides and an exact McNemar test.
   ```bash
   python -m evals.shadow.run --primary-run evals/results/20261218T163824Z_deepseek-flash_v3_dev --prompt-version v4
   ```

Output: `evals/results/<ts>_shadow_<candidate>_vs_<primary>/` with `config.json`, `raw.jsonl`, `summary.json` (outcome, intent and tool-set agreement; outcome transitions such as `answer -> decline`; approvals the candidate would have requested; simulated cases; violations; latency and cost) and `divergences.md` (every disagreement with the candidate's reply, for a person to judge better / worse / same).

## Promotion rule

Promote the candidate only if `side_effect_violations` = 0, every outcome transition in `divergences.md` has been reviewed and the intended changes dominate (for v4: `answer/clarify -> decline` on not-found orders, `request_approval -> answer` on unrequested proposals), and the eval-case comparison shows no regression.

## Limits

- The simulator mutated order state while it ran (approved cancellations and refunds). Shadow reseeds before each session, so a session that came after an executed action in the original run can see a different order status. Compare such divergences with care, or replay only the first N sessions.
- It replays; it does not mirror live traffic. A live mirror would call the same `replay` from the API after responding to the customer (with `orderpilot.variant = shadow` on the spans); not built, because the simulator replay already covers the rubric's offline comparison.

## Results (`deepseek-flash`, simulator `20261218T101618Z_sim_seed7_deepseek-flash`, limit 120)

| Candidate (vs `v3` single primary) | Units / turns | Outcome / intent agreement | Key transitions | Violations | Mean latency / cost | Decision |
|---|---|---|---|---|---|---|
| `v4` single (`20261218T224222Z`) | 120 / 152 | 0.9408 / 0.9079 | `answer/clarify → decline` (4), `escalate → answer` (2), `answer → escalate/request_approval/clarify` (3) | **0** (41 simulated cases, 11 approvals captured) | 4.22 s / $0.00438 | **Promote `v4` single** (0 violations, intended `decline` transitions on not-found/ungrounded turns) |
| `v4` two_role (`20261218T225134Z`) | 120 / 152 | 0.9342 / 0.8947 | `answer/clarify → decline` (4), `answer → clarify` (3), `escalate ↔ answer` (2) (5 reviewer revisions) | **0** (42 simulated cases, 11 approvals captured) | 4.59 s / $0.00487 | Do not promote `two_role` (adds latency/cost without improving over `v4` single) |
