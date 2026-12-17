from __future__ import annotations

from app.tools.schemas import ErrorCode, ToolError


class ToolFailure(Exception):
    """Raised by tool handlers; the executor converts it into a structured ToolError."""

    def __init__(self, code: ErrorCode, message: str):
        super().__init__(message)
        self.error = ToolError.of(code, message)
