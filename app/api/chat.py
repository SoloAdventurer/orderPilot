from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.agent.graph import SAFE_FAILURE_REPLY
from app.agent.interface import TurnInput, TurnResult
from app.agent.runtime import run_turn
from app.agent.state import Outcome
from app.api.sessions import append_history, authenticated_customer, load_or_create_session
from app.config import get_settings
from app.database.audit import write_audit_event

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
def chat(req: ChatRequest, customer_id: str = Depends(authenticated_customer)) -> ChatResponse:
    correlation_id = uuid.uuid4().hex
    session_id, history = load_or_create_session(req.session_id, customer_id)
    write_audit_event(correlation_id=correlation_id, session_id=session_id, actor="customer",
                      action="request_received", outcome="ok")

    try:
        result = run_turn(TurnInput(session_id=session_id, customer_id=customer_id,
                                    correlation_id=correlation_id, message=req.message, history=history))
    except Exception:
        # Last-resort guard: never surface a stack trace; hand the customer to a human.
        log.exception("agent crashed (correlation_id=%s)", correlation_id)
        result = TurnResult(response=SAFE_FAILURE_REPLY, outcome=Outcome.ESCALATE, risk_flags=["agent_error"])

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
