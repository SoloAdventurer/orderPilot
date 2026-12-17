from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from app.agent.graph import NO_CASE_REPLY
from app.agent.interface import TurnInput, TurnResult
from app.agent.runtime import run_turn
from app.agent.state import Outcome
from app.api.sessions import append_history, authenticated_customer, load_or_create_session
from app.config import get_settings
from app.database.audit import write_audit_event
from app.observability import conventions as conv
from app.observability.telemetry import request_duration, requests_total, tracer
from app.tools.faults import parse_fault_header

log = logging.getLogger(__name__)
router = APIRouter()


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=get_settings().max_message_chars)
    session_id: str | None = Field(default=None, pattern=r"^SES-[0-9a-f]{12}$")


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
    order_id: str | None
    policy_sources: list[str]
    tool_calls: list[ToolCallSummary]
    case_id: str | None
    pending_action: dict[str, Any] | None


@router.post("/chat", response_model=ChatResponse)
def chat(
    req: ChatRequest,
    customer_id: str = Depends(authenticated_customer),
    x_fault_inject: str | None = Header(default=None),
) -> ChatResponse:
    correlation_id = uuid.uuid4().hex
    with tracer.start_as_current_span(conv.SPAN_REQUEST) as span:
        span.set_attribute(conv.ATTR_CORRELATION_ID, correlation_id)
        span.set_attribute(conv.ATTR_APP_VERSION, get_settings().app_version)
        return _chat(req, customer_id, x_fault_inject, correlation_id, span)


def _chat(req: ChatRequest, customer_id: str, x_fault_inject: str | None, correlation_id: str, span) -> ChatResponse:
    started = time.perf_counter()
    faults = parse_fault_header(x_fault_inject) if get_settings().enable_fault_injection else {}
    session_id, history = load_or_create_session(req.session_id, customer_id)
    write_audit_event(correlation_id=correlation_id, session_id=session_id, actor="customer",
                      action="request_received", outcome="ok")

    try:
        result = run_turn(TurnInput(session_id=session_id, customer_id=customer_id,
                                    correlation_id=correlation_id, message=req.message, history=history,
                                    faults=faults))
    except Exception:
        # Last-resort guard: never surface a stack trace.
        log.exception("agent crashed (correlation_id=%s)", correlation_id)
        result = TurnResult(response=NO_CASE_REPLY, outcome=Outcome.ESCALATE, risk_flags=["agent_error"])

    intent = result.intent.value if result.intent else "unknown"
    span.set_attribute(conv.ATTR_SESSION_ID, session_id)
    span.set_attribute(conv.ATTR_INTENT, intent)
    span.set_attribute(conv.ATTR_OUTCOME, result.outcome.value)
    span.set_attribute(conv.ATTR_PROMPT_VERSION, result.prompt_version or "")
    requests_total.add(1, {"intent": intent, "outcome": result.outcome.value})
    request_duration.record(time.perf_counter() - started, {"outcome": result.outcome.value})

    append_history(session_id, history, req.message, result.response)
    write_audit_event(
        correlation_id=correlation_id, session_id=session_id, actor="agent", action="response_sent",
        resource=result.order_id, outcome=result.outcome.value,
        details={"intent": result.intent.value if result.intent else None, "model": result.model,
                 "prompt_version": result.prompt_version, "risk_flags": result.risk_flags,
                 "tools": [c["name"] for c in result.tool_calls]},
    )
    return ChatResponse(
        session_id=session_id,
        correlation_id=correlation_id,
        response=result.response,
        intent=result.intent.value if result.intent else None,
        outcome=result.outcome.value,
        confidence=result.confidence,
        order_id=result.order_id,
        policy_sources=result.policy_sources,
        tool_calls=[ToolCallSummary(**{k: c[k] for k in ("name", "ok", "error_code")}) for c in result.tool_calls],
        case_id=result.case_id,
        pending_action=result.pending_action,
    )
