"""Fault injection for demos, the traffic simulator and evals. Only active when
ENABLE_FAULT_INJECTION=true; the API reads requested faults from the X-Fault-Inject
header ("get_tracking_status=timeout,get_order=slow") into ToolContext.faults."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from app.tools.errors import ToolFailure
from app.tools.schemas import TOOLS, ErrorCode, ToolContext

FAULT_KINDS = ("timeout", "unavailable", "malformed", "slow")
SLOW_DELAY_S = 1.5


def parse_fault_header(value: str | None) -> dict[str, str]:
    """Parse "tool=kind,..." keeping only known tools and kinds; anything else is ignored."""
    faults: dict[str, str] = {}
    for part in (value or "").split(","):
        tool, _, kind = part.strip().partition("=")
        if tool in TOOLS and kind in FAULT_KINDS:
            faults[tool] = kind
    return faults


def faulty(name: str, kind: str, handler: Callable[[ToolContext, BaseModel], Any], *,
           real_timeout: bool = True) -> Callable[[ToolContext, BaseModel], Any]:
    """Wrap a handler so it fails the way `kind` describes."""

    def run(ctx: ToolContext, inp: BaseModel) -> Any:
        if kind == "timeout":
            if real_timeout:  # exercise the executor's real timeout path
                time.sleep(TOOLS[name].timeout_s + 0.5)
            raise ToolFailure(ErrorCode.TOOL_TIMEOUT, "The tool did not respond in time.")
        if kind == "unavailable":
            raise ToolFailure(ErrorCode.DEPENDENCY_UNAVAILABLE, "The order database is temporarily unavailable.")
        if kind == "malformed":
            return {"malformed": True}
        time.sleep(SLOW_DELAY_S)
        return handler(ctx, inp)

    return run
