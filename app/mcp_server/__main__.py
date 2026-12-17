"""stdio entry point: `MCP_CUSTOMER_ID=CUS-100 python -m app.mcp_server`.

For MCP Inspector / desktop clients during demos. The identity is fixed for the
whole process from MCP_CUSTOMER_ID; there is no way to switch customer per call.
"""

from __future__ import annotations

import os
import uuid

import anyio
from mcp.server.stdio import stdio_server

from app.mcp_server.server import build_server
from app.tools.schemas import ToolContext


async def _main() -> None:
    session = f"MCP-{uuid.uuid4().hex[:12]}"
    ctx = ToolContext(session_id=session, customer_id=os.environ["MCP_CUSTOMER_ID"], correlation_id=session)
    server = build_server(fixed_context=ctx)
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(_main)
