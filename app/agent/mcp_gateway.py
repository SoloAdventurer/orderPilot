"""The agent's only path to tools: an MCP client session to the OrderPilot MCP server.

The graph is synchronous, MCP is async, so one long-lived client session runs on a
background event loop and `call()` blocks on it. The server is connected in-process
(memory streams, real MCP protocol messages); the customer identity travels in
request `_meta`, set here from the session's ToolContext, never from model output.
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

from mcp import Client
from mcp.server import Server

from app.agent.state import ToolCallRecord
from app.mcp_server.server import CONTEXT_META_KEY, RECORD_META_KEY, TRACE_META_KEY, build_server
from app.observability.telemetry import inject_trace_context
from app.tools.schemas import ErrorCode, ToolContext, ToolError, ToolResult

CALL_TIMEOUT_S = 30.0  # above any tool timeout x retries; the executor enforces per-tool timeouts


class McpToolGateway:
    def __init__(self, server: Server | None = None):
        self._server = server or build_server()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="mcp-client", daemon=True)
        self._thread.start()
        self._ready = threading.Event()
        self._client: Client | None = None
        self._stop: asyncio.Event | None = None
        self._session = asyncio.run_coroutine_threadsafe(self._serve(), self._loop)
        if not self._ready.wait(timeout=15) or self._client is None:
            raise RuntimeError("MCP client session failed to start")
        self._tools = self._run(self._list_tools())

    async def _serve(self) -> None:
        self._stop = asyncio.Event()
        try:
            async with Client(self._server) as client:
                self._client = client
                self._ready.set()
                await self._stop.wait()
        finally:
            self._ready.set()

    def _run(self, coro, timeout: float = CALL_TIMEOUT_S):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    async def _list_tools(self) -> list[dict[str, Any]]:
        listed = await self._client.list_tools()
        return [{"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
                for t in listed.tools]

    def tool_definitions(self) -> list[dict[str, Any]]:
        """Tools discovered over MCP, in the provider-neutral {name, description, input_schema} form."""
        return [dict(t) for t in self._tools]

    def call(self, name: str, arguments: dict[str, Any], ctx: ToolContext) -> tuple[ToolResult, ToolCallRecord]:
        started = time.perf_counter()
        try:
            res = self._run(self._client.call_tool(
                name, arguments, read_timeout_seconds=CALL_TIMEOUT_S,
                meta={CONTEXT_META_KEY: ctx.model_dump(mode="json"), TRACE_META_KEY: inject_trace_context()},
            ), timeout=CALL_TIMEOUT_S + 5)
            result = ToolResult.model_validate(res.structured_content)
            record = (res.meta or {}).get(RECORD_META_KEY)
        except Exception:  # timeout, transport or protocol failure: same envelope as a tool failure
            result = ToolResult(ok=False, error=ToolError.of(ErrorCode.DEPENDENCY_UNAVAILABLE,
                                                             "The tool service did not respond."))
            record = None
        if record is None:
            record = {"name": name, "arguments": arguments, "ok": result.ok,
                      "error_code": result.error.code.value if result.error else None,
                      "latency_ms": round((time.perf_counter() - started) * 1000, 1), "attempt": 1}
        return result, record

    def close(self) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        try:
            self._session.result(timeout=5)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)


_gateway: McpToolGateway | None = None
_lock = threading.Lock()


def get_gateway() -> McpToolGateway:
    global _gateway
    if _gateway is None:
        with _lock:
            if _gateway is None:
                _gateway = McpToolGateway()
    return _gateway
