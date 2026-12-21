from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path
from pydantic import BaseModel, Field, field_validator

from app.agent.graph import NO_CASE_REPLY
from app.agent.interface import TurnInput, TurnResult
from app.agent.runtime import decide_approval, run_turn
from app.agent.state import Outcome
from app.api.sessions import append_history, load_or_create_session
from app.api.rate_limit_dependency import rate_limited_customer
from app.config import get_settings
from app.database.approvals import ApprovalError
from app.database.audit import write_audit_event
from app.memory import case_memory
from app.observability import conventions as conv
from app.observability.telemetry import request_duration, requests_total, tracer
from app.tools.faults import parse_fault_header
from app.tools.schemas import APPROVAL_ID_PATTERN

log = logging.getLogger(__name__)
router = APIRouter()

SESSION_ID_PATTERN = r"^SES-[0-9a-f]{12}$"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=get_settings().max_message_chars)
    session_id: str | None = Field(default=None, pattern=SESSION_ID_PATTERN)

    @field_validator("message")
    @classmethod
    def no_nul(cls, v: str) -> str:
        # Postgres text/JSONB cannot store U+0000: reject it before any model call (found by tests/test_fuzz.py).
        if "\x00" in v:
            raise ValueError("message must not contain NUL characters")
        return v


class DecisionRequest(BaseModel):
    session_id: str = Field(pattern=SESSION_ID_PATTERN)
    decision: Literal["approve", "reject"]


class ToolCallSummary(BaseModel):
    name: str
    ok: bool
    error_code: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    correlation_id: str
    response: str
    intent: str | None
    outcome: str
    confidence: float | None
    confidence_label: str | None  # heuristic estimate, not a calibrated probability
    order_id: str | None
    policy_sources: list[str]
    evidence: list[dict[str, Any]]
    tool_calls: list[ToolCallSummary]
    case_id: str | None
    pending_action: dict[str, Any] | None
    approval_status: str | None


def confidence_label(value: float | None) -> str | None:
    if value is None:
        return None
    return "high" if value >= 0.8 else "medium" if value >= 0.5 else "low"


def _finish_request(session_id: str, history: list[dict[str, str]], user_text: str, result: TurnResult,
                    correlation_id: str, started: float, span) -> ChatResponse:
    intent = result.intent.value if result.intent else "unknown"
    span.set_attribute(conv.ATTR_SESSION_ID, session_id)
    span.set_attribute(conv.ATTR_INTENT, intent)
    span.set_attribute(conv.ATTR_OUTCOME, result.outcome.value)
    span.set_attribute(conv.ATTR_PROMPT_VERSION, result.prompt_version or "")
    requests_total.add(1, {"intent": intent, "outcome": result.outcome.value})
    request_duration.record(time.perf_counter() - started, {"outcome": result.outcome.value})

    append_history(session_id, history, user_text, result.response)
    write_audit_event(
        correlation_id=correlation_id, session_id=session_id, actor="agent", action="response_sent",
        resource=result.order_id, outcome=result.outcome.value,
        details={"intent": result.intent.value if result.intent else None, "model": result.model,
                 "prompt_version": result.prompt_version, "risk_flags": result.risk_flags,
                 "tools": [c["name"] for c in result.tool_calls], "case_id": result.case_id,
                 "approval_id": result.pending_action["approval_id"] if result.pending_action else None},
    )
    return ChatResponse(
        session_id=session_id,
        correlation_id=correlation_id,
        response=result.response,
        intent=result.intent.value if result.intent else None,
        outcome=result.outcome.value,
        confidence=result.confidence,
        confidence_label=confidence_label(result.confidence),
        order_id=result.order_id,
        policy_sources=result.policy_sources,
        evidence=result.evidence,
        tool_calls=[ToolCallSummary(**{k: c[k] for k in ("name", "ok", "error_code")}) for c in result.tool_calls],
        case_id=result.case_id,
        pending_action=result.pending_action,
        approval_status=result.approval_status,
    )


@router.post("/chat", response_model=ChatResponse)
def chat(
    req: ChatRequest,
    customer_id: str = Depends(rate_limited_customer),
    x_fault_inject: str | None = Header(default=None),
) -> ChatResponse:
    correlation_id = uuid.uuid4().hex
    with tracer.start_as_current_span(conv.SPAN_REQUEST) as span:
        span.set_attribute(conv.ATTR_CORRELATION_ID, correlation_id)
        span.set_attribute(conv.ATTR_APP_VERSION, get_settings().app_version)
        started = time.perf_counter()
        faults = parse_fault_header(x_fault_inject) if get_settings().enable_fault_injection else {}
        session_id, history = load_or_create_session(req.session_id, customer_id)
        write_audit_event(correlation_id=correlation_id, session_id=session_id, actor="customer",
                          action="request_received", outcome="ok")
        try:
            result = run_turn(TurnInput(session_id=session_id, customer_id=customer_id,
                                        correlation_id=correlation_id, message=req.message, history=history,
                                        faults=faults))
        except ApprovalError as exc:  # typed yes/no raced with a button click or expiry
            result = TurnResult(response=exc.message, outcome=Outcome.ANSWER)
        except Exception:
            # Last-resort guard: never surface a stack trace.
            log.exception("agent crashed (correlation_id=%s)", correlation_id)
            result = TurnResult(response=NO_CASE_REPLY, outcome=Outcome.ESCALATE, risk_flags=["agent_error"])
        return _finish_request(session_id, history, req.message, result, correlation_id, started, span)


@router.post("/approvals/{approval_id}", response_model=ChatResponse)
def decide(
    req: DecisionRequest,
    approval_id: str = Path(pattern=APPROVAL_ID_PATTERN),
    customer_id: str = Depends(rate_limited_customer),
) -> ChatResponse:
    """Approve/Reject buttons. The approval must belong to this customer and session, still be
    pending and unexpired; only then does the paused agent resume and run the action."""
    correlation_id = uuid.uuid4().hex
    with tracer.start_as_current_span(conv.SPAN_APPROVAL) as span:
        span.set_attribute(conv.ATTR_CORRELATION_ID, correlation_id)
        started = time.perf_counter()
        session_id, history = load_or_create_session(req.session_id, customer_id)
        write_audit_event(correlation_id=correlation_id, session_id=session_id, actor="customer",
                          action="approval_decision_received", resource=approval_id, outcome=req.decision)
        decision = "approved" if req.decision == "approve" else "rejected"
        try:
            result = decide_approval(approval_id, decision, session_id=session_id, customer_id=customer_id,
                                     correlation_id=correlation_id)
        except ApprovalError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message) from None
        except Exception:
            log.exception("approval execution crashed (correlation_id=%s)", correlation_id)
            result = TurnResult(response=NO_CASE_REPLY, outcome=Outcome.ESCALATE, risk_flags=["agent_error"])
        label = "[Approved the proposed action]" if decision == "approved" else "[Rejected the proposed action]"
        return _finish_request(session_id, history, label, result, correlation_id, started, span)


@router.delete("/memory")
def forget_me(customer_id: str = Depends(rate_limited_customer)) -> dict[str, int]:
    """Delete all case memory for the authenticated customer (memory policy: deletion on request)."""
    deleted = case_memory.forget(customer_id)
    write_audit_event(correlation_id=uuid.uuid4().hex, actor="customer", action="memory_deleted",
                      outcome="ok", details={"rows": deleted})
    return {"deleted": deleted}
