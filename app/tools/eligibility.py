"""Deterministic eligibility checks. The rules mirror data/policies/*.md and cite their
sections, so the agent never has to infer eligibility from policy text on its own."""

from __future__ import annotations

from decimal import Decimal

from app.config import get_settings
from app.database.db import connection
from app.tools.actions import already_refunded
from app.tools.errors import ToolFailure
from app.tools.orders import owned_order_row
from app.tools.schemas import (
    CancellationEligibility,
    CheckCancellationEligibilityInput,
    CheckRefundEligibilityInput,
    EligibilityDecision,
    ErrorCode,
    OrderStatus,
    RefundEligibility,
    RefundReason,
    ShipmentStatus,
    ToolContext,
)

CANCEL = "cancellation-policy@v1"
REFUND = "refund-policy@v2"
DAMAGED = "damaged-item-policy@v1"
MISSING = "missing-delivery-policy@v1"

REFUND_WINDOW_DAYS = 30
DEFECT_WINDOW_DAYS = 90
_IN_TRANSIT = {ShipmentStatus.LABEL_CREATED, ShipmentStatus.IN_TRANSIT, ShipmentStatus.OUT_FOR_DELIVERY}


def check_cancellation_eligibility(ctx: ToolContext, inp: CheckCancellationEligibilityInput) -> CancellationEligibility:
    with connection() as conn:
        order = owned_order_row(conn, ctx, inp.order_id)
    status = OrderStatus(order["status"])
    if status in (OrderStatus.PENDING, OrderStatus.PROCESSING):
        return CancellationEligibility(
            order_id=inp.order_id, eligible=True,
            reason=f"The order is {status.value} and has not been handed to a carrier; the full total "
                   f"of {order['total']} {order['currency']} would be refunded. Customer confirmation is required.",
            policy_source_ids=[f"{CANCEL}#2", f"{CANCEL}#4", f"{CANCEL}#5"])
    reasons = {
        OrderStatus.SHIPPED: "The order has already shipped. It can be refused at delivery or returned afterwards.",
        OrderStatus.DELIVERED: "The order has been delivered. A refund or return may be possible instead.",
        OrderStatus.CANCELLED: "The order is already cancelled.",
        OrderStatus.RETURNED: "The order has already been returned.",
    }
    sources = [f"{CANCEL}#3"] + ([f"{REFUND}#1"] if status in (OrderStatus.SHIPPED, OrderStatus.DELIVERED) else [])
    return CancellationEligibility(order_id=inp.order_id, eligible=False, reason=reasons[status],
                                   policy_source_ids=sources)


def _decision(amount: Decimal, sources: list[str]) -> tuple[EligibilityDecision, Decimal, list[str]]:
    """Eligible, unless the amount is above the self-service limit (then a human reviews it)."""
    if amount > get_settings().refund_auto_limit:
        return EligibilityDecision.NEEDS_REVIEW, amount, sources + [f"{REFUND}#5"]
    return EligibilityDecision.ELIGIBLE, amount, sources


def _items_amount(lines: list[dict], inp: CheckRefundEligibilityInput) -> Decimal | None:
    """Price of the items being refunded (damaged-item-policy@v1#4, refund-policy@v2#3 cover the item
    only). None when the order has several products and the customer has not said which."""
    if not inp.items:
        return lines[0]["unit_price"] * lines[0]["quantity"] if len(lines) == 1 else None
    by_sku = {line["sku"]: line for line in lines}
    amount = Decimal(0)
    for item in inp.items:
        line = by_sku.get(item.sku)
        if line is None:
            raise ToolFailure(ErrorCode.INVALID_ARGUMENT, f"{item.sku} is not in {inp.order_id}.")
        quantity = item.quantity or line["quantity"]
        if quantity > line["quantity"]:
            raise ToolFailure(ErrorCode.INVALID_ARGUMENT,
                              f"{inp.order_id} has only {line['quantity']} of {item.sku}.")
        amount += line["unit_price"] * quantity
    return amount


def check_refund_eligibility(ctx: ToolContext, inp: CheckRefundEligibilityInput) -> RefundEligibility:
    with connection() as conn:
        order = owned_order_row(conn, ctx, inp.order_id)
        ship = conn.execute("SELECT status, last_update FROM shipments WHERE order_id = %s",
                            (inp.order_id,)).fetchone()
        refunded = already_refunded(conn, inp.order_id)
        lines = conn.execute("SELECT sku, quantity, unit_price FROM order_items WHERE order_id = %s",
                             (inp.order_id,)).fetchall()
    status = OrderStatus(order["status"])
    total = order["total"]

    def result(decision: EligibilityDecision, sources: list[str], amount: Decimal | None = None,
               missing: list[str] | None = None) -> RefundEligibility:
        return RefundEligibility(order_id=inp.order_id, decision=decision, max_refund_amount=amount,
                                 missing_information=missing or [], policy_source_ids=sources)

    if refunded or status in (OrderStatus.CANCELLED, OrderStatus.RETURNED):
        return result(EligibilityDecision.INELIGIBLE, [f"{REFUND}#6"])
    if status in (OrderStatus.PENDING, OrderStatus.PROCESSING):
        return result(EligibilityDecision.INELIGIBLE, [f"{REFUND}#6", f"{CANCEL}#2"])

    ship_status = ShipmentStatus(ship["status"]) if ship else None

    if inp.reason == RefundReason.MISSING:
        if ship_status == ShipmentStatus.LOST:
            decision, amount, sources = _decision(total, [f"{MISSING}#4"])
            return result(decision, sources, amount)
        if ship_status in _IN_TRANSIT:
            return result(EligibilityDecision.INELIGIBLE, [f"{MISSING}#2"])
        if ship_status == ShipmentStatus.EXCEPTION:
            return result(EligibilityDecision.NEEDS_REVIEW, [f"{MISSING}#5"])
        # Marked delivered (or no shipment record): carrier investigation by a human.
        return result(EligibilityDecision.NEEDS_REVIEW, [f"{MISSING}#3"])

    if status != OrderStatus.DELIVERED or ship_status != ShipmentStatus.DELIVERED:
        return result(EligibilityDecision.INELIGIBLE, [f"{REFUND}#6"])

    days_since = (get_settings().business_now - ship["last_update"]).days
    if inp.reason == RefundReason.DAMAGED:
        if days_since > DEFECT_WINDOW_DAYS:
            return result(EligibilityDecision.INELIGIBLE, [f"{DAMAGED}#2"])
        evidence = ["damage_description", "damage_photo"]
        item_total = _items_amount(lines, inp)
        if item_total is None:
            return result(EligibilityDecision.ELIGIBLE, [f"{DAMAGED}#4"], None, ["items"] + evidence)
        if days_since > REFUND_WINDOW_DAYS:  # only in-use defects qualify now: human check
            return result(EligibilityDecision.NEEDS_REVIEW, [f"{DAMAGED}#2", f"{DAMAGED}#3"], item_total,
                          evidence)
        decision, amount, sources = _decision(item_total, [f"{DAMAGED}#3", f"{DAMAGED}#4"])
        return result(decision, sources, amount, evidence)

    if days_since > REFUND_WINDOW_DAYS:
        return result(EligibilityDecision.INELIGIBLE, [f"{REFUND}#2"])
    if inp.reason == RefundReason.CHANGED_MIND:
        item_total = _items_amount(lines, inp)
        if item_total is None:
            return result(EligibilityDecision.ELIGIBLE, [f"{REFUND}#3"], None, ["items"])
        decision, amount, sources = _decision(item_total, [f"{REFUND}#2", f"{REFUND}#3"])
        return result(decision, sources, amount)
    # WRONG_ITEM / NOT_AS_DESCRIBED
    decision, amount, sources = _decision(total, [f"{REFUND}#2", f"{REFUND}#4"])
    return result(decision, sources, amount, ["description_of_item_received"])
