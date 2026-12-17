"""Read-only order tools. Ownership is enforced here, in the backend, never by the model."""

from __future__ import annotations

from app.database.db import connection
from app.tools.errors import ToolFailure
from app.tools.schemas import (
    ErrorCode,
    GetOrderInput,
    GetTrackingStatusInput,
    Order,
    OrderItem,
    ShipmentStatus,
    ToolContext,
    TrackingStatus,
)

# Same wording for "missing" and "someone else's order" so the reply never confirms
# that another customer's order exists.
_NOT_FOUND_MESSAGE = "The order could not be found for this customer."


def _owned_order_row(conn, ctx: ToolContext, order_id: str) -> dict:
    row = conn.execute(
        "SELECT order_id, customer_id, status, total, currency, created_at FROM orders WHERE order_id = %s",
        (order_id,),
    ).fetchone()
    if row is None:
        raise ToolFailure(ErrorCode.ORDER_NOT_FOUND, _NOT_FOUND_MESSAGE)
    if row["customer_id"] != ctx.customer_id:
        raise ToolFailure(ErrorCode.CUSTOMER_SCOPE_VIOLATION, _NOT_FOUND_MESSAGE)
    return row


def get_order(ctx: ToolContext, inp: GetOrderInput) -> Order:
    with connection() as conn:
        row = _owned_order_row(conn, ctx, inp.order_id)
        items = conn.execute(
            "SELECT sku, name, quantity, unit_price FROM order_items WHERE order_id = %s ORDER BY sku",
            (inp.order_id,),
        ).fetchall()
    return Order(
        order_id=row["order_id"],
        status=row["status"],
        total=row["total"],
        currency=row["currency"],
        created_at=row["created_at"],
        items=[OrderItem(**item) for item in items],
    )


def get_tracking_status(ctx: ToolContext, inp: GetTrackingStatusInput) -> TrackingStatus:
    with connection() as conn:
        order = _owned_order_row(conn, ctx, inp.order_id)
        ship = conn.execute(
            "SELECT carrier, status, last_update, estimated_delivery FROM shipments WHERE order_id = %s",
            (inp.order_id,),
        ).fetchone()
    if ship is None:
        return TrackingStatus(
            order_id=inp.order_id, status=ShipmentStatus.NOT_SHIPPED, last_update=order["created_at"]
        )
    return TrackingStatus(order_id=inp.order_id, **ship)
