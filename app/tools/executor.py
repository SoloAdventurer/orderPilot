"""Single entry point for running a tool: validate -> run with timeout -> bounded retry -> validate output.

Used by the agent (M2) and the MCP server. Never raises for tool-level problems;
always returns a ToolResult plus a ToolCallRecord for state, evals and audit.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

import psycopg
from pydantic import BaseModel, ValidationError

from app.agent.state import ToolCallRecord
from app.config import get_settings
from app.observability import conventions as conv
from app.observability.telemetry import record_tool, tracer
from app.tools import cases, eligibility, orders, policy
from app.tools.errors import ToolFailure
from app.tools.faults import faulty
from app.tools.schemas import TOOLS, ErrorCode, ToolContext, ToolError, ToolResult

log = logging.getLogger(__name__)

Handler = Callable[[ToolContext, BaseModel], BaseModel]

# Tools implemented so far. The approval-gated action tools return ACTION_NOT_ALLOWED until Day 3.
HANDLERS: dict[str, Handler] = {
    "get_order": orders.get_order,
    "get_tracking_status": orders.get_tracking_status,
    "search_policy": policy.search_policy,
    "check_cancellation_eligibility": eligibility.check_cancellation_eligibility,
    "check_refund_eligibility": eligibility.check_refund_eligibility,
    "create_support_case": cases.create_support_case,
}

_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="tool")
RETRY_BACKOFF_S = 0.2


def _validation_message(exc: ValidationError) -> str:
    # Field names and error types only; never echo the (possibly malicious) input values.
    parts = [f"{'.'.join(str(p) for p in e['loc']) or 'input'}: {e['type']}" for e in exc.errors()]
    return "Invalid arguments - " + "; ".join(parts)[:250]


def _run_once(handler: Handler, ctx: ToolContext, inp: BaseModel, timeout_s: float) -> BaseModel:
    future = _pool.submit(handler, ctx, inp)
    try:
        return future.result(timeout=timeout_s)
    except FutureTimeout:
        future.cancel()
        raise ToolFailure(ErrorCode.TOOL_TIMEOUT, f"The tool did not respond within {timeout_s:g}s.") from None


def execute_tool(name: str, arguments: dict[str, Any], ctx: ToolContext) -> tuple[ToolResult, ToolCallRecord]:
    with tracer.start_as_current_span(conv.SPAN_TOOL.format(tool=name[:40])):
        result, record = _execute_tool(name, arguments, ctx)
        record_tool(record["name"][:40], record["ok"], record["error_code"], record["attempt"],
                    record["latency_ms"] / 1000)
    return result, record


def _execute_tool(name: str, arguments: dict[str, Any], ctx: ToolContext) -> tuple[ToolResult, ToolCallRecord]:
    started = time.perf_counter()
    attempt = 1

    def done(result: ToolResult) -> tuple[ToolResult, ToolCallRecord]:
        record: ToolCallRecord = {
            "name": name,
            "arguments": arguments,
            "ok": result.ok,
            "error_code": result.error.code.value if result.error else None,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "attempt": attempt,
        }
        return result, record

    def fail(code: ErrorCode, message: str) -> tuple[ToolResult, ToolCallRecord]:
        return done(ToolResult(ok=False, error=ToolError.of(code, message)))

    spec = TOOLS.get(name)
    if spec is None:
        return fail(ErrorCode.INVALID_ARGUMENT, f"Unknown tool '{name[:40]}'.")
    handler = HANDLERS.get(name)
    if handler is None:
        return fail(ErrorCode.ACTION_NOT_ALLOWED, f"Tool '{name}' is not available yet.")
    if not isinstance(arguments, dict):
        return fail(ErrorCode.INVALID_ARGUMENT, "Arguments must be a JSON object.")
    try:
        inp = spec.input_model.model_validate(arguments)
    except ValidationError as exc:
        return fail(ErrorCode.INVALID_ARGUMENT, _validation_message(exc))
    if spec.requires_approval:
        # Day 3: approval records are checked here before execution.
        return fail(ErrorCode.APPROVAL_REQUIRED, "This action needs explicit customer approval first.")

    fault = ctx.faults.get(name) if get_settings().enable_fault_injection else None
    if fault:
        handler = faulty(name, fault, handler)
        log.warning("fault injected: tool=%s kind=%s", name, fault)

    while True:
        try:
            output = _run_once(handler, ctx, inp, spec.timeout_s)
            data = spec.output_model.model_validate(output)
            return done(ToolResult(ok=True, data=data.model_dump(mode="json")))
        except ToolFailure as exc:
            error = exc.error
        except ValidationError:
            log.exception("tool %s returned malformed output", name)
            error = ToolError.of(ErrorCode.DEPENDENCY_UNAVAILABLE, "The tool returned malformed data.")
        except psycopg.Error:
            log.exception("tool %s database error", name)
            error = ToolError.of(ErrorCode.DEPENDENCY_UNAVAILABLE, "The order database is temporarily unavailable.")
        if not error.retryable or attempt > spec.max_retries:
            return done(ToolResult(ok=False, error=error))
        time.sleep(RETRY_BACKOFF_S * 2 ** (attempt - 1))
        attempt += 1


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(dict(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


def tool_definitions(names: list[str] | None = None) -> list[dict[str, Any]]:
    """Provider-neutral tool definitions (name, description, JSON input schema) for the agent and MCP."""
    selected = names or [n for n in TOOLS if n in HANDLERS]
    return [
        {
            "name": n,
            "description": TOOLS[n].description,
            "input_schema": _inline_refs(TOOLS[n].input_model.model_json_schema()),
        }
        for n in selected
    ]
