"""OrderPilot MCP server (spec section 7): exposes the safe order and policy tools.

Tool names, input schemas and error codes come straight from the shared contract in
app/tools/schemas.py, and every call runs through the same executor (validation,
ownership checks, timeouts, retries). Exposed: tools with `expose_via_mcp=True`.
The approval-gated action tools (request_cancellation, issue_simulated_refund) are
never listed or callable here.

Identity: tool arguments never carry a customer ID. The caller's identity is a
ToolContext supplied by the host, not the model:
  - in-process (the agent backend): request `_meta["orderpilot/context"]`, set by the
    backend from the authenticated session; the LLM has no way to write `_meta`.
  - stdio (`python -m app.mcp_server`): fixed at start-up from MCP_CUSTOMER_ID, and any
    `_meta` context is ignored.
"""

from __future__ import annotations

from typing import Any

import anyio
import mcp.types as types
from mcp.server import Server
from pydantic import ValidationError

from app.observability.telemetry import attached_trace_context
from app.tools.executor import HANDLERS, execute_tool, tool_definitions
from app.tools.schemas import TOOLS, ErrorCode, ToolContext, ToolError, ToolResult

SERVER_NAME = "orderpilot-tools"
CONTEXT_META_KEY = "orderpilot/context"
RECORD_META_KEY = "orderpilot/record"
TRACE_META_KEY = "orderpilot/trace"  # W3C traceparent, so tool spans join the request trace

MCP_TOOLS = [name for name, spec in TOOLS.items() if spec.expose_via_mcp and name in HANDLERS]


def _result(result: ToolResult, record: dict[str, Any] | None = None) -> types.CallToolResult:
    payload = result.model_dump(mode="json", exclude_none=True)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=result.model_dump_json(exclude_none=True))],
        structured_content=payload,
        is_error=not result.ok,
        _meta={RECORD_META_KEY: record} if record else None,
    )


def _error(code: ErrorCode, message: str) -> types.CallToolResult:
    return _result(ToolResult(ok=False, error=ToolError.of(code, message)))


def build_server(fixed_context: ToolContext | None = None) -> Server:
    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[
            types.Tool(
                name=d["name"],
                description=d["description"],
                input_schema=d["input_schema"],
                annotations=types.ToolAnnotations(
                    read_only_hint=TOOLS[d["name"]].permission == "read",
                    destructive_hint=False,
                    idempotent_hint=TOOLS[d["name"]].permission == "read" or d["name"] == "create_support_case",
                    open_world_hint=False,
                ),
            )
            for d in tool_definitions(MCP_TOOLS)
        ])

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        if params.name not in MCP_TOOLS:
            return _error(ErrorCode.ACTION_NOT_ALLOWED, f"Tool '{params.name[:40]}' is not available over MCP.")
        if fixed_context is not None:
            tool_ctx = fixed_context
        else:
            try:
                tool_ctx = ToolContext.model_validate((ctx.meta or {}).get(CONTEXT_META_KEY))
            except ValidationError:
                return _error(ErrorCode.CUSTOMER_SCOPE_VIOLATION, "No authenticated customer context.")
        trace_carrier = (ctx.meta or {}).get(TRACE_META_KEY)

        def run() -> tuple[ToolResult, dict[str, Any]]:
            with attached_trace_context(trace_carrier):
                return execute_tool(params.name, dict(params.arguments or {}), tool_ctx)

        # The executor is synchronous (DB + thread-pool timeouts); keep it off the event loop.
        result, record = await anyio.to_thread.run_sync(run)
        return _result(result, dict(record))

    return Server(SERVER_NAME, version="0.2.0", on_list_tools=list_tools, on_call_tool=call_tool,
                  instructions="Order-support tools for the signed-in customer of the OrderPilot demo store.")
