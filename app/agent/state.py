"""Agent state contract (spec section 6). Owned by M2; changes via reviewed PR.

Keep personal data out of state: store IDs and tool results, not free-form PII.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, TypedDict

MAX_STEPS_PER_REQUEST = 8
MAX_TOOL_CALLS_PER_REQUEST = 6
LOOP_GUARD_REPEATS = 2  # same tool + same args more than this -> stop and escalate


class Intent(str, Enum):
    TRACK_ORDER = "track_order"
    CANCEL_ORDER = "cancel_order"
    REFUND_REQUEST = "refund_request"
    MISSING_DELIVERY = "missing_delivery"
    POLICY_QUESTION = "policy_question"
    REQUEST_HUMAN = "request_human"
    OUT_OF_SCOPE = "out_of_scope"


class Outcome(str, Enum):
    ANSWER = "answer"
    CLARIFY = "clarify"
    REQUEST_APPROVAL = "request_approval"
    EXECUTE_ACTION = "execute_action"
    ESCALATE = "escalate"
    DECLINE = "decline"


class RiskFlag(str, Enum):
    PROMPT_INJECTION_SUSPECTED = "prompt_injection_suspected"
    SCOPE_VIOLATION = "scope_violation"
    CONFLICTING_DATA = "conflicting_data"
    REPEATED_TOOL_FAILURE = "repeated_tool_failure"
    REFUND_OVER_LIMIT = "refund_over_limit"
    ACCOUNT_SECURITY = "account_security"
    LOW_CONFIDENCE = "low_confidence"


class ToolCallRecord(TypedDict):
    name: str
    arguments: dict[str, Any]
    ok: bool
    error_code: str | None
    latency_ms: float
    attempt: int


class PendingAction(TypedDict):
    approval_id: str
    tool: Literal["request_cancellation", "issue_simulated_refund"]
    arguments: dict[str, Any]
    expires_at: str  # ISO-8601


class AgentState(TypedDict, total=False):
    session_id: str
    customer_id: str  # from authenticated session only, never from model output
    correlation_id: str
    faults: dict[str, str]  # injected tool faults (demo/testing only; ignored unless enabled)
    messages: list[dict[str, str]]  # {"role": ..., "content": ...}
    intent: Intent | None
    order_id: str | None
    tool_results: list[ToolCallRecord]
    retrieved_policy_sources: list[str]
    risk_flags: list[RiskFlag]
    confidence: float  # heuristic estimate in [0, 1]; not calibrated unless measured
    pending_action: PendingAction | None
    approval_status: Literal["none", "pending", "approved", "rejected", "expired"]
    outcome: Outcome | None
    step_count: int
    final_response: str | None
    prompt_version: str
    model: str
    # runtime bookkeeping
    llm_messages: list[dict[str, Any]]  # provider-format transcript for the current turn
    pending_tool_calls: list[dict[str, Any]]  # [{"id", "name", "input"}] from the last LLM step
    tool_feedback: list[dict[str, Any]]  # tool_result blocks for calls validate_action refused
    case_id: str | None  # support case opened this turn (by the model or create_escalation)
    thread_id: str  # LangGraph checkpoint thread; an approval resumes this thread
    memory: list[str]  # case-memory lines for this customer (app/memory), loaded by the runtime
    evidence: list[dict[str, Any]]  # short summaries of successful tool results, shown in the UI
    facts: dict[str, dict[str, Any]]  # "<tool>:<order_id>" -> result data, for checking proposals in code
    finish_call_id: str | None
    proposal_rejections: int
    action_result: dict[str, Any] | None
    escalation_case_failed: bool
    finish: dict[str, Any] | None  # arguments of the model's `finish` call
    reviews: list[dict[str, Any]]  # two-role experiment only: Policy Reviewer verdicts this turn
    review_rounds: int
    llm_calls: int
    input_tokens: int
    output_tokens: int
