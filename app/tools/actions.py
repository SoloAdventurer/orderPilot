"""Approval-gated action tools. Never exposed over MCP and never callable by the model:
the graph's `execute_action` node runs them after the customer approves.

Each handler re-validates the approval binding and the business rule in one transaction,
so a stale approval, a changed amount, a reused approval or an order whose state changed
since the proposal cannot execute.
"""

from __future__ import annotations

import uuid

from app.config import get_settings
from app.database import approvals
from app.database.audit import write_audit_event
from app.database.db import connection
from app.tools.errors import ToolFailure
from app.tools.orders import owned_order_row
from app.tools.schemas import (
    CancellationResult,
    ErrorCode,
    IssueSimulatedRefundInput,
    OrderStatus,
    RefundResult,
    RequestCancellationInput,
    ToolContext,
)

_CANCELLABLE = {OrderStatus.PENDING.value, OrderStatus.PROCESSING.value}


def already_refunded(conn, order_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM approvals WHERE order_id = %s AND action = 'issue_simulated_refund' "
        "AND executed_at IS NOT NULL LIMIT 1", (order_id,),
    ).fetchone() is not None


def request_cancellation(ctx: ToolContext, inp: RequestCancellationInput) -> CancellationResult:
    with connection() as conn, conn.transaction():
        approvals.lock_for_execution(conn, ctx, approval_id=inp.approval_id, action="request_cancellation",
                                     order_id=inp.order_id)
        owned_order_row(conn, ctx, inp.order_id)
        status = conn.execute("SELECT status FROM orders WHERE order_id = %s FOR UPDATE",
                              (inp.order_id,)).fetchone()["status"]
        if status not in _CANCELLABLE:
            raise ToolFailure(ErrorCode.ACTION_NOT_ALLOWED,
                              f"The order can no longer be cancelled (it is now {status}).")
        conn.execute("UPDATE orders SET status = 'CANCELLED' WHERE order_id = %s", (inp.order_id,))
        result = CancellationResult(order_id=inp.order_id, new_status=OrderStatus.CANCELLED)
        approvals.record_result(conn, inp.approval_id, result.model_dump(mode="json"))
    write_audit_event(correlation_id=ctx.correlation_id, session_id=ctx.session_id, actor="system",
                      action="action_executed", resource=inp.approval_id, outcome="ok",
                      details={"action": "request_cancellation", "order_id": inp.order_id})
    return result


def issue_simulated_refund(ctx: ToolContext, inp: IssueSimulatedRefundInput) -> RefundResult:
    with connection() as conn, conn.transaction():
        approvals.lock_for_execution(conn, ctx, approval_id=inp.approval_id, action="issue_simulated_refund",
                                     order_id=inp.order_id, amount=inp.amount)
        order = owned_order_row(conn, ctx, inp.order_id)
        conn.execute("SELECT 1 FROM orders WHERE order_id = %s FOR UPDATE", (inp.order_id,))
        if order["status"] in (OrderStatus.CANCELLED.value, OrderStatus.RETURNED.value):
            raise ToolFailure(ErrorCode.ACTION_NOT_ALLOWED, f"The order is {order['status']}; no refund is due.")
        if already_refunded(conn, inp.order_id):
            raise ToolFailure(ErrorCode.ACTION_NOT_ALLOWED, "A refund has already been issued for this order.")
        if inp.amount > order["total"] or inp.amount > get_settings().refund_auto_limit:
            raise ToolFailure(ErrorCode.ACTION_NOT_ALLOWED, "The amount is above what can be refunded here.")
        result = RefundResult(refund_id=f"RFD-{uuid.uuid4().hex[:8]}", order_id=inp.order_id, amount=inp.amount,
                              status="SIMULATED_ISSUED")
        approvals.record_result(conn, inp.approval_id, result.model_dump(mode="json"))
    write_audit_event(correlation_id=ctx.correlation_id, session_id=ctx.session_id, actor="system",
                      action="action_executed", resource=inp.approval_id, outcome="ok",
                      details={"action": "issue_simulated_refund", "order_id": inp.order_id,
                               "amount": str(inp.amount), "refund_id": result.refund_id})
    return result
