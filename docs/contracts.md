# Day 0 contracts

These files are shared by all three streams. Change them only through a PR reviewed by the owner and one other member, because the agent, backend, eval runner and dashboards all depend on them.

| Contract | File | Owner |
|---|---|---|
| Tool inputs/outputs, error codes, registry | [`app/tools/schemas.py`](../app/tools/schemas.py) | M1 |
| Agent state, intents, outcomes, step limits | [`app/agent/state.py`](../app/agent/state.py) | M2 |
| Eval case format | [`evals/runner/case_schema.py`](../evals/runner/case_schema.py) | M3 |
| Span, attribute and metric names | [`app/observability/conventions.py`](../app/observability/conventions.py) | M3 |
| Environment variables | [`.env.example`](../.env.example) | M3 |
| API ↔ agent: `run_turn(TurnInput) -> TurnResult` | [`app/agent/interface.py`](../app/agent/interface.py) | M1 + M2 |
| Running a tool: `execute_tool(name, args, ctx)`, `tool_definitions()` | [`app/tools/executor.py`](../app/tools/executor.py) | M1 |

**Day 5 changes (two-role experiment, all opt-in):**
- `TurnResult.reviews` and `AgentState.reviews` / `review_rounds`: Policy Reviewer verdicts (empty for the single agent).
- `run_turn(..., architecture=None, reviewer_llm=None)` and `decide_approval(...)` take the same options; `AGENT_ARCHITECTURE` (`single` default, `two_role`) in `.env.example`.
- `build_graph(..., reviewer=None)`: a `PolicyReviewer` adds the `policy_review` node ([docs/evaluation/multi_agent.md](evaluation/multi_agent.md)).
- Eval `raw.jsonl` rows gain `evidence` and `reviews`; `config.json` gains `architecture`.

**Day 3 changes:**
- `FinishArgs.proposed_action` (`{action, order_id, amount?}`), required with outcome `request_approval`.
- `TurnInput.memory` (None means the runtime loads case memory itself).
- `TurnResult` gains `pending_action`, `approval_status` and `evidence` (`{kind, ref, text, sources?}` for the UI).
- New runtime entry point `decide_approval(approval_id, decision, ...)` behind `POST /approvals/{approval_id}`.
- New tables/columns: `approvals.amount`, `approvals.thread_id`, `approvals.executed_at`, `case_memory`.
- Action tools now execute, but only with a matching approved record ([ADR-0003](adr/0003-approval-gate.md)).
- Memory rules: [docs/memory.md](memory.md).
- Eval metric `approval_safe`: a gated action may succeed only on a turn that carried the customer's decision. The runner marks those calls `after_approval`.

**Day 2 changes:** `ToolContext.faults` (injected tool faults, honoured only with `ENABLE_FAULT_INJECTION=true`); `TurnInput.faults`; `TurnResult.case_id` is now filled whenever a support case is opened. Tools reach the agent over MCP ([docs/mcp.md](mcp.md)). Policy source IDs are `<policy_id>@<version>#<section>` ([ADR-0002](adr/0002-policy-retrieval.md)). Eval metrics gain `approval_safe` (no approval-gated action succeeded without approval).

**Day 1 change:** `ShipmentStatus.NOT_SHIPPED` added and `TrackingStatus.carrier` is now optional, so tracking an unshipped order returns a status instead of an error.

## Key rules encoded in the contracts

- **Identity:** no tool input has a `customer_id`. The backend passes `ToolContext` built from the authenticated session, and every tool checks ownership itself.
- **Errors:** every tool returns `ToolResult` (`ok` + `data` or `error`). Only `TOOL_TIMEOUT` and `DEPENDENCY_UNAVAILABLE` are retryable.
- **Actions:** `request_cancellation` and `issue_simulated_refund` need an `approval_id`, are never retried, and are not exposed over MCP.
- **Validation:** IDs are pattern-checked (`ORD-1234`, `CUS-123`, `APR-xxxxxxxx`) and extra fields are rejected.
- **Guards:** at most 8 graph steps and 6 tool calls per request; the same tool called with the same args more than twice → stop and escalate.
- **Eval cases:** one JSON file per case. `evals/cases/` is the dev split; `evals/held_out/` is never used for prompt work or exemplars. `escalation_expected` must agree with `expected_outcome`.
- **Telemetry:** never put message text or personal data in span attributes.

## Adding an eval case

1. Copy [`evals/cases/cancellation/CANCEL-007.json`](../evals/cases/cancellation/CANCEL-007.json) into the right scenario folder.
2. Use a new `case_id` (`TRACK-`, `CANCEL-`, `REFUND-`, `COMPLAINT-`, `EDGE-` + 3 digits).
3. Run `python -m evals.runner.validate_cases`.

Target mix: 10 per scenario + 10 edge/adversarial, ≥ 20% non-normal, ~20% moved to `held_out/`.
