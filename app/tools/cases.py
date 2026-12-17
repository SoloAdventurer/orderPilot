"""`create_support_case`: hand a conversation to a human queue (simulated)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone

from app.database.audit import write_audit_event
from app.database.db import connection
from app.tools.orders import owned_order_row
from app.tools.schemas import CreateSupportCaseInput, SupportCase, ToolContext

# First match wins; the queue only routes the case, it grants no permissions.
_QUEUES = [
    ("security", re.compile(r"account|security|fraud|hack|password|identity", re.I)),
    ("safety", re.compile(r"smoke|fire|overheat|spark|injur|unsafe", re.I)),
    ("damages", re.compile(r"damage|broken|defect|crack", re.I)),
    ("delivery", re.compile(r"missing|lost|deliver|carrier|exception|track", re.I)),
    ("refunds", re.compile(r"refund|return|money|charge", re.I)),
]
DEDUP_WINDOW = timedelta(hours=1)


def _queue(reason: str) -> str:
    return next((q for q, pattern in _QUEUES if pattern.search(reason)), "general")


def create_support_case(ctx: ToolContext, inp: CreateSupportCaseInput) -> SupportCase:
    queue = _queue(inp.reason)
    with connection() as conn:
        if inp.order_id:
            owned_order_row(conn, ctx, inp.order_id)
        # Idempotent within a short window so a retried or repeated request doesn't open duplicates.
        existing = conn.execute(
            "SELECT case_id, status, queue, created_at FROM support_cases "
            "WHERE customer_id = %s AND order_id IS NOT DISTINCT FROM %s AND queue = %s "
            "AND status = 'OPEN' AND created_at > %s ORDER BY created_at DESC LIMIT 1",
            (ctx.customer_id, inp.order_id, queue, datetime.now(timezone.utc) - DEDUP_WINDOW),
        ).fetchone()
        if existing:
            return SupportCase(**existing)
        row = conn.execute(
            "INSERT INTO support_cases (case_id, customer_id, order_id, status, queue, reason, evidence_summary) "
            "VALUES (%s, %s, %s, 'OPEN', %s, %s, %s) RETURNING case_id, status, queue, created_at",
            (f"CASE-{uuid.uuid4().hex[:8]}", ctx.customer_id, inp.order_id, queue, inp.reason, inp.evidence_summary),
        ).fetchone()
    write_audit_event(correlation_id=ctx.correlation_id, session_id=ctx.session_id, actor="agent",
                      action="support_case_created", resource=row["case_id"], outcome="ok",
                      details={"queue": queue, "order_id": inp.order_id})
    return SupportCase(**row)
