# OrderPilot MCP server

`app/mcp_server/server.py` (low-level `mcp.server.Server`, MCP Python SDK 2.x). The agent discovers and calls **all** of its tools through this server (`app/agent/mcp_gateway.py`). Nothing in the agent calls a tool function directly.

## Tools

Schemas are generated from the Pydantic models in [`app/tools/schemas.py`](../app/tools/schemas.py), so this table and the server always match. `?` = optional argument.

| Tool | Arguments | Returns (`data`) | Permission | Timeout | Retries |
|---|---|---|---|---|---|
| `get_order` | `order_id` | Order | read | 3s | 2 |
| `get_tracking_status` | `order_id` | TrackingStatus | read | 3s | 2 |
| `search_policy` | `query`, `policy_type`?, `k`? | PolicySearchResult | read | 5s | 1 |
| `check_cancellation_eligibility` | `order_id` | CancellationEligibility | read | 3s | 1 |
| `check_refund_eligibility` | `order_id`, `reason`, optional `items` (sku, quantity) | RefundEligibility | read | 3s | 1 |
| `create_support_case` | `order_id`?, `reason`, `evidence_summary` | SupportCase | action (no approval; idempotent for 1 h per customer/order/queue) | 5s | 0 |

**Not exposed:** `request_cancellation` and `issue_simulated_refund`. They are not listed, and calling them returns `ACTION_NOT_ALLOWED`. They run only after the customer approves, from the backend's `execute_action` node and never from the model. Each one re-validates its approval record in the same transaction ([ADR-0003](adr/0003-approval-gate.md)).

There are no raw SQL, shell, or file tools. Every query is parameterised.

Tool annotations: read tools are `readOnlyHint=true`. No tool is `destructiveHint`. `openWorldHint=false` because everything is a local simulation.

## Identity and permissions

- No tool argument contains a customer ID. Extra fields are rejected (`extra="forbid"`), so the model cannot inject one.
- The caller's `ToolContext` (session, customer, correlation ID) comes from the **host**:
  - **In-process (agent backend):** in request `_meta["orderpilot/context"]`, which the backend fills from the authenticated session. The LLM only produces tool names and arguments, never `_meta`. A call without a valid context fails with `CUSTOMER_SCOPE_VIOLATION`.
  - **stdio (`MCP_CUSTOMER_ID=CUS-100 python -m app.mcp_server`):** fixed for the process at start-up. Any `_meta` context is ignored. Use this for MCP Inspector or desktop-client demos.
- Every order tool checks ownership in the backend. Another customer's order returns the same message as a missing order, so the reply never confirms that the order exists.

## Results and errors

Every call returns a `ToolResult` envelope as `structuredContent` (and as JSON text), and sets `isError` when `ok` is false:

```json
{"ok": false, "error": {"code": "ORDER_NOT_FOUND", "message": "The order could not be found for this customer.", "retryable": false}}
```

| Code | Meaning | Retried |
|---|---|---|
| `ORDER_NOT_FOUND` / `CUSTOMER_SCOPE_VIOLATION` | missing, or not this customer's order (same message) | no |
| `INVALID_ARGUMENT` | schema validation failed (field names only; input values are never echoed) | no |
| `POLICY_NOT_FOUND` | no policy section above the relevance floor (`RETRIEVAL_MIN_SCORE`) | no |
| `TOOL_TIMEOUT` / `DEPENDENCY_UNAVAILABLE` | transient failure | yes, up to the tool's retry count, with exponential backoff |
| `APPROVAL_REQUIRED` / `ACTION_NOT_ALLOWED` | action needs approval / not available here | no |

`_meta["orderpilot/record"]` on the result carries the call record (latency, attempts, error code) for agent state, evals and audit. `_meta["orderpilot/trace"]` on the request carries the W3C trace context, so tool spans join the request trace.

## Guards before MCP (agent side, `validate_action`)

Before a call reaches the server, the graph refuses:
- unknown tools and approval-gated tools,
- calls whose arguments fail the schema (so no call goes out with missing arguments),
- an identical call made more than twice (loop guard),
- any call beyond 6 tool calls in a request.

Refused calls are returned to the model as tool errors and counted in `orderpilot_guard_blocks_total{guard}`.

## Fault injection (demo / simulator)

With `ENABLE_FAULT_INJECTION=true`, the `X-Fault-Inject` header on `POST /chat` makes named tools fail for that request: `get_tracking_status=timeout,get_order=slow`. The kinds are `timeout` (a real sleep past the timeout), `unavailable`, `malformed` (bad output, so the schema check fails) and `slow` (+1.5 s). Unknown tools and kinds are ignored. With the flag off, the header is ignored.
