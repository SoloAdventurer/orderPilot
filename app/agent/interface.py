"""Contract between the API (M1) and the agent (M2).

The API calls `app.agent.runtime.run_turn(turn: TurnInput) -> TurnResult`.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.agent.state import Intent, Outcome


class TurnInput(BaseModel):
    session_id: str
    customer_id: str  # from the authenticated session; the agent must not override it
    correlation_id: str
    message: str
    history: list[dict[str, str]] = Field(default_factory=list)  # prior {"role", "content"} text turns
    faults: dict[str, str] = Field(default_factory=dict)  # from X-Fault-Inject; honoured only if enabled
    memory: list[str] | None = None  # case-memory lines; None = the runtime loads them for customer_id


class TurnResult(BaseModel):
    response: str
    intent: Intent | None = None
    outcome: Outcome
    confidence: float | None = Field(default=None, ge=0, le=1)
    order_id: str | None = None
    policy_sources: list[str] = Field(default_factory=list)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)  # ToolCallRecord dicts
    risk_flags: list[str] = Field(default_factory=list)
    case_id: str | None = None
    pending_action: dict[str, Any] | None = None  # PendingAction awaiting the customer's decision
    approval_status: str | None = None  # none | pending | approved | rejected
    evidence: list[dict[str, Any]] = Field(default_factory=list)  # {"kind", "ref", "text", "sources"?}
    model: str | None = None
    prompt_version: str | None = None
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reviews: list[dict[str, Any]] = Field(default_factory=list)  # two-role experiment: Policy Reviewer verdicts
