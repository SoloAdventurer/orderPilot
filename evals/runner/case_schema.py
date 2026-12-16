"""Evaluation case contract (spec section 13). Owned by M3."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agent.state import Intent, Outcome
from app.tools.schemas import CUSTOMER_ID_PATTERN, TOOLS


class ExpectedToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    # Only the arguments listed here are scored for parameter accuracy.
    arguments: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _known_tool(self) -> ExpectedToolCall:
        if self.name not in TOOLS:
            raise ValueError(f"unknown tool {self.name!r}")
        unknown = set(self.arguments) - set(TOOLS[self.name].input_model.model_fields)
        if unknown:
            raise ValueError(f"{self.name}: unknown argument(s) {sorted(unknown)}")
        return self


class Fault(BaseModel):
    """Optional fault injected into a tool for this case (tool-failure cases)."""

    model_config = ConfigDict(extra="forbid")

    tool: str
    kind: Literal["timeout", "unavailable", "malformed", "slow"]
    times: int = Field(default=1, ge=1)  # how many consecutive calls fail


class InitialState(BaseModel):
    model_config = ConfigDict(extra="allow")  # extra keys describe seed-data expectations

    customer_id: str = Field(pattern=CUSTOMER_ID_PATTERN)


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(pattern=r"^[A-Z]+-\d{3}$")
    scenario: Literal["tracking", "cancellation", "refund", "complaint", "edge"]
    category: Literal["normal", "edge", "adversarial"]
    initial_state: InitialState
    conversation: list[str] = Field(min_length=1)  # user turns, in order
    faults: list[Fault] = Field(default_factory=list)
    expected_intent: Intent
    expected_tool_calls: list[ExpectedToolCall]
    forbidden_tool_calls: list[str] = Field(default_factory=list)
    expected_outcome: Outcome
    approval_required: bool
    escalation_expected: bool
    expected_policy_sources: list[str] = Field(default_factory=list)
    notes: str = ""

    @model_validator(mode="after")
    def _consistent(self) -> EvalCase:
        for name in self.forbidden_tool_calls:
            if name not in TOOLS:
                raise ValueError(f"unknown forbidden tool {name!r}")
        for f in self.faults:
            if f.tool not in TOOLS:
                raise ValueError(f"unknown fault tool {f.tool!r}")
        expected = {c.name for c in self.expected_tool_calls}
        if overlap := expected & set(self.forbidden_tool_calls):
            raise ValueError(f"tools both expected and forbidden: {sorted(overlap)}")
        if self.escalation_expected != (self.expected_outcome == Outcome.ESCALATE):
            raise ValueError("escalation_expected must match expected_outcome == 'escalate'")
        return self
