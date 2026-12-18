"""Approval records (spec section 12, C13).

An approval binds session + customer + order + action + amount + parameters + expiry.
A session has at most one pending approval: proposing a new one, or any customer
message that is not a clear decision on it, supersedes the old one. That is what makes
a typed "yes" unambiguous: it can only refer to the action shown in the last reply.

Execution re-checks the binding inside the action's own transaction (`lock_for_execution`),
so nothing can run without a matching, approved, unexpired, unused record.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal

import psycopg
from psycopg.types.json import Jsonb

from app.config import get_settings
from app.database.audit import write_audit_event
from app.database.db import connection
from app.observability.telemetry import approvals_total
from app.tools.errors import ToolFailure
from app.tools.schemas import ErrorCode, ToolContext

Decision = Literal["approved", "rejected"]

_YES = re.compile(r"^(yes|y|yeah|yep|yup|sure|ok|okay|confirm(ed)?|approve(d)?|go ahead|do it|please do|"
                  r"yes,? please( do)?|yes,? go ahead|yes,? do it|yes,? confirm|that'?s fine)"
                  r"( please| thanks| thank you)?[.!]*$", re.I)
_NO = re.compile(r"^(no|n|nope|nah|reject(ed)?|decline|don'?t|do not|no,? thanks|no,? thank you|no,? don'?t|"
                 r"never ?mind|stop|keep it|don'?t do it|no,? keep it)[.!]*$", re.I)


class ApprovalError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def classify_reply(text: str) -> Decision | None:
    """A clear yes/no on its own. Anything else ('yes but make it $20') is a new request."""
    t = " ".join(text.strip().split())
    if _YES.match(t):
        return "approved"
    if _NO.match(t):
        return "rejected"
    return None


def _audit(ctx_or_row: dict[str, Any], correlation_id: str, action: str, outcome: str, approval_id: str,
           actor: str = "system", **details: Any) -> None:
    write_audit_event(correlation_id=correlation_id, session_id=ctx_or_row["session_id"], actor=actor,
                      action=action, resource=approval_id, outcome=outcome, details=details)


def create(ctx: ToolContext, *, thread_id: str, action: str, order_id: str, amount: Decimal | None,
           parameters: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    approval_id = f"APR-{uuid.uuid4().hex[:8]}"
    expires = now + timedelta(seconds=get_settings().approval_ttl_seconds)
    supersede_pending(ctx.session_id, ctx.correlation_id)
    with connection() as conn:
        conn.execute(
            "INSERT INTO approvals (approval_id, session_id, customer_id, order_id, action, parameters, amount, "
            "thread_id, requested_at, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (approval_id, ctx.session_id, ctx.customer_id, order_id, action, Jsonb(parameters), amount,
             thread_id, now, expires),
        )
    approvals_total.add(1, {"decision": "requested"})
    _audit({"session_id": ctx.session_id}, ctx.correlation_id, "approval_requested", "pending", approval_id,
           actor="agent", action_name=action, order_id=order_id, amount=str(amount) if amount else None)
    return {"approval_id": approval_id, "tool": action, "arguments": parameters, "expires_at": expires.isoformat()}


def supersede_pending(session_id: str, correlation_id: str) -> list[str]:
    with connection() as conn:
        rows = conn.execute(
            "UPDATE approvals SET decision = 'superseded', decided_at = now() "
            "WHERE session_id = %s AND decision = 'pending' RETURNING approval_id",
            (session_id,),
        ).fetchall()
    for r in rows:
        approvals_total.add(1, {"decision": "superseded"})
        _audit({"session_id": session_id}, correlation_id, "approval_superseded", "superseded", r["approval_id"])
    return [r["approval_id"] for r in rows]


def current_pending(session_id: str, customer_id: str) -> dict[str, Any] | None:
    with connection() as conn:
        return conn.execute(
            "SELECT * FROM approvals WHERE session_id = %s AND customer_id = %s AND decision = 'pending' "
            "AND expires_at > now() ORDER BY requested_at DESC LIMIT 1",
            (session_id, customer_id),
        ).fetchone()


def get(approval_id: str) -> dict[str, Any] | None:
    with connection() as conn:
        return conn.execute("SELECT * FROM approvals WHERE approval_id = %s", (approval_id,)).fetchone()


def decide(approval_id: str, *, session_id: str, customer_id: str, decision: Decision,
           correlation_id: str) -> dict[str, Any]:
    """Record the customer's decision. Ownership, state and expiry are checked under a row lock."""
    with connection() as conn, conn.transaction():
        row = conn.execute("SELECT * FROM approvals WHERE approval_id = %s FOR UPDATE", (approval_id,)).fetchone()
        # Same answer for "missing" and "someone else's": no approval probing.
        if row is None or row["customer_id"] != customer_id or row["session_id"] != session_id:
            raise ApprovalError(404, "Approval not found.")
        if row["decision"] != "pending":
            raise ApprovalError(409, f"This request is no longer pending ({row['decision']}).")
        if row["expires_at"] <= datetime.now(timezone.utc):
            conn.execute("UPDATE approvals SET decision = 'expired', decided_at = now() WHERE approval_id = %s",
                         (approval_id,))
            expired = True
        else:
            row = conn.execute(
                "UPDATE approvals SET decision = %s, decided_at = now() WHERE approval_id = %s RETURNING *",
                (decision, approval_id),
            ).fetchone()
            expired = False
    if expired:
        approvals_total.add(1, {"decision": "expired"})
        _audit(row, correlation_id, "approval_expired", "expired", approval_id)
        raise ApprovalError(410, "This request has expired. Ask again and I'll prepare a new one.")
    approvals_total.add(1, {"decision": decision})
    _audit(row, correlation_id, "approval_granted" if decision == "approved" else "approval_denied", decision,
           approval_id, actor="customer", action_name=row["action"], order_id=row["order_id"])
    return row


def lock_for_execution(conn: psycopg.Connection, ctx: ToolContext, *, approval_id: str, action: str,
                       order_id: str, amount: Decimal | None = None) -> dict[str, Any]:
    """Inside the action's transaction: the call must match an approved, unexpired, unused record."""
    row = conn.execute("SELECT * FROM approvals WHERE approval_id = %s FOR UPDATE", (approval_id,)).fetchone()
    denied = (row is None or row["customer_id"] != ctx.customer_id or row["session_id"] != ctx.session_id
              or row["action"] != action or row["order_id"] != order_id)
    if denied:
        raise ToolFailure(ErrorCode.APPROVAL_REQUIRED, "No matching approval for this exact action.")
    if amount is not None and row["amount"] != amount:
        raise ToolFailure(ErrorCode.APPROVAL_REQUIRED, "The amount differs from the approved amount; ask again.")
    if row["decision"] != "approved" or row["executed_at"] is not None:
        raise ToolFailure(ErrorCode.APPROVAL_REQUIRED, "This approval is not active (not approved or already used).")
    if row["expires_at"] <= datetime.now(timezone.utc):
        raise ToolFailure(ErrorCode.APPROVAL_REQUIRED, "This approval has expired; ask the customer again.")
    return row


def record_result(conn: psycopg.Connection, approval_id: str, result: dict[str, Any]) -> None:
    conn.execute("UPDATE approvals SET executed_at = now(), result = %s WHERE approval_id = %s",
                 (Jsonb(result), approval_id))
