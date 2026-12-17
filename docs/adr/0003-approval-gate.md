# ADR-0003: Approval gate for cancellations and refunds

- **Status:** accepted (Day 3)
- **Owner:** M1 (backend), M2 (graph)

## Context

Spec section 12 and C13 say:
- Cancellation and refund execution must require explicit customer approval.
- The approval must bind the customer/session, the exact order, the action, the amount, the parameters, the approval time, an expiry and the execution result.
- Changed parameters need a new approval.
- A vague "yes" counts only if it clearly refers to the action currently shown.

The agent is an LLM, so it must be impossible, not just discouraged, for it to execute these actions.

## Decision

**The model can only propose.**
- `request_cancellation` and `issue_simulated_refund` are not exposed over MCP and are never in the model's tool list.
- If the model calls one anyway, `validate_action` refuses it (`APPROVAL_REQUIRED`).
- To propose, the model ends its turn with `finish(outcome="request_approval", proposed_action={action, order_id, amount?})`.

**The proposal is checked in code** (`request_approval` node). It must be backed by an eligibility result from the same turn:
- `check_cancellation_eligibility.eligible == true`, or
- `check_refund_eligibility.decision == ELIGIBLE` with `0 < amount <= max_refund_amount` and `amount <= REFUND_AUTO_LIMIT`.

Otherwise the model gets `PROPOSAL_REJECTED` and must fix the proposal or choose another outcome. After two rejections the turn escalates. A self-reported confidence below 0.5 also blocks a proposal.

**The approval record is authoritative.** `approvals` stores:
- `session_id`, `customer_id`, `order_id`, `action`, `amount`, `parameters`;
- `requested_at`, `expires_at` (`APPROVAL_TTL_SECONDS`, default 600);
- `decision`, `decided_at`, `executed_at`, `result`.

A session has at most one `pending` approval:
- Proposing a new one supersedes the old one.
- Any customer message that is not a clear yes/no also supersedes it.

So a typed "yes" can only refer to the action in the last reply. "Yes but only $20" is not a decision; it is a new request, and needs a new approval with the new amount.

**The graph pauses (LangGraph `interrupt`).** After `compose_response`, the `await_approval` node interrupts. The paused state lives in an `InMemorySaver` keyed by `thread_id`, which is stored on the approval record. Two things resume it:
- `POST /approvals/{approval_id}` (the UI's Approve/Reject buttons);
- a clear yes/no typed in the same session.

Both go through `approvals.decide()`. It checks, under a row lock, that the record:
- belongs to the same customer and session (a mismatch returns `404`, the same as a missing record);
- is still pending (otherwise `409`);
- is unexpired (otherwise `410`).

Only then does `execute_action` run. It makes no LLM call, and the confirmation text is deterministic.

**Execution re-checks everything.** In the same DB transaction as the state change, the action tool:
- locks the approval and requires an exact match on approval, customer, session, action, order and amount, plus `decision='approved'`, unexpired and `executed_at IS NULL`;
- re-checks the business rule: the order is still cancellable, or not already refunded.

A replayed, reused, stale or tampered call cannot execute. If the action times out or its dependency fails, the outcome is unknown. In that case the customer is told not to retry and a support case is opened.

**Restart safety.** If the paused graph is gone (process restart), the runtime executes from the approval record directly (`perform_decision`). The record holds everything needed, and the tool re-validates it.

**Audit trail.** All events go to `audit_events`, which is append-only:
- `request_received`, `tool_invoked` (one per tool call: data access), `approval_requested`, `approval_superseded`;
- `approval_granted`, `approval_denied`, `approval_expired`;
- `action_executed`, `support_case_created`, `response_sent`, `memory_deleted`.

Only IDs and outcomes are stored, never message text.

## Consequences

- The model can't execute an action even if it ignores its prompt. `tests/test_approvals.py` covers the paths:
  - forged tool calls;
  - proposals that don't match eligibility;
  - another customer or session deciding;
  - expiry, reuse, changed amount, supersession;
  - restart fallback.
- An extra LLM step is avoided after approval, so execution is fast and the confirmation can't hallucinate.
- `InMemorySaver` only works with a single app process. For several workers, swap in `langgraph-checkpoint-postgres`. The DB fallback already keeps approvals correct.
- A partial refund ("just $20") needs the model to re-run the eligibility check in the new turn. The v3 prompt says so, and the code enforces it.
