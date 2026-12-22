"""Tool contract: typed inputs/outputs, structured errors, and the tool registry.

This module is the single source of truth shared by the backend (M1), the agent
(M2), and the evaluation runner (M3). Change it only through a reviewed PR.

Security rule: no tool input contains a customer_id. The customer identity comes
from the authenticated session via ToolContext, never from model output.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

ORDER_ID_PATTERN = r"^ORD-\d{4}$"
CUSTOMER_ID_PATTERN = r"^CUS-\d{3}$"
APPROVAL_ID_PATTERN = r"^APR-[0-9a-f]{8}$"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------- errors

class ErrorCode(str, Enum):
    ORDER_NOT_FOUND = "ORDER_NOT_FOUND"
    CUSTOMER_SCOPE_VIOLATION = "CUSTOMER_SCOPE_VIOLATION"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    POLICY_NOT_FOUND = "POLICY_NOT_FOUND"
    TOOL_TIMEOUT = "TOOL_TIMEOUT"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    ACTION_NOT_ALLOWED = "ACTION_NOT_ALLOWED"


# Only transient failures may be retried; never authorization or argument errors.
RETRYABLE_CODES = frozenset({ErrorCode.TOOL_TIMEOUT, ErrorCode.DEPENDENCY_UNAVAILABLE})


class ToolError(StrictModel):
    code: ErrorCode
    message: str = Field(max_length=300)
    retryable: bool

    @classmethod
    def of(cls, code: ErrorCode, message: str) -> ToolError:
        return cls(code=code, message=message, retryable=code in RETRYABLE_CODES)


T = TypeVar("T")


class ToolResult(StrictModel, Generic[T]):
    """Envelope returned by every tool: exactly one of data / error is set."""

    ok: bool
    data: T | None = None
    error: ToolError | None = None

    @model_validator(mode="after")
    def _one_of(self) -> ToolResult[T]:
        if self.ok != (self.data is not None) or self.ok == (self.error is not None):
            raise ValueError("ok=True requires data only; ok=False requires error only")
        return self


class ToolContext(StrictModel):
    """Injected by the backend from the session. Never produced by the LLM."""

    session_id: str
    customer_id: str = Field(pattern=CUSTOMER_ID_PATTERN)
    correlation_id: str
    faults: dict[str, str] = Field(default_factory=dict)  # tool -> fault kind; honoured only if enabled


# ---------------------------------------------------------------- domain enums

class OrderStatus(str, Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SHIPPED = "SHIPPED"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"
    RETURNED = "RETURNED"


class ShipmentStatus(str, Enum):
    NOT_SHIPPED = "NOT_SHIPPED"  # order exists but has no shipment yet
    LABEL_CREATED = "LABEL_CREATED"
    IN_TRANSIT = "IN_TRANSIT"
    OUT_FOR_DELIVERY = "OUT_FOR_DELIVERY"
    DELIVERED = "DELIVERED"
    EXCEPTION = "EXCEPTION"
    LOST = "LOST"


class PolicyType(str, Enum):
    CANCELLATION = "cancellation"
    REFUND = "refund"
    DAMAGED_ITEM = "damaged_item"
    MISSING_DELIVERY = "missing_delivery"
    SHIPPING_FAQ = "shipping_faq"


class RefundReason(str, Enum):
    DAMAGED = "DAMAGED"
    MISSING = "MISSING"
    WRONG_ITEM = "WRONG_ITEM"
    NOT_AS_DESCRIBED = "NOT_AS_DESCRIBED"
    CHANGED_MIND = "CHANGED_MIND"


class EligibilityDecision(str, Enum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    NEEDS_REVIEW = "NEEDS_REVIEW"


# ---------------------------------------------------------------- inputs

class GetOrderInput(StrictModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)


class GetTrackingStatusInput(StrictModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)


class SearchPolicyInput(StrictModel):
    query: str = Field(min_length=3, max_length=500)
    policy_type: PolicyType | None = None
    k: int = Field(default=3, ge=1, le=10)


class CheckCancellationEligibilityInput(StrictModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)


class RefundItem(StrictModel):
    sku: str = Field(min_length=1, max_length=40)
    quantity: int | None = Field(default=None, ge=1, le=100,
                                 description="How many of this line; omit for the whole line.")


class CheckRefundEligibilityInput(StrictModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    reason: RefundReason
    items: list[RefundItem] | None = Field(
        default=None, max_length=20,
        description="DAMAGED and CHANGED_MIND refund only the affected items: list them (sku from get_order). "
                    "Required when the order has more than one product.")


class CreateSupportCaseInput(StrictModel):
    order_id: str | None = Field(default=None, pattern=ORDER_ID_PATTERN)
    reason: str = Field(min_length=3, max_length=200)
    evidence_summary: str = Field(min_length=3, max_length=2000)


class RequestCancellationInput(StrictModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    approval_id: str = Field(pattern=APPROVAL_ID_PATTERN)


class IssueSimulatedRefundInput(StrictModel):
    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    amount: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    approval_id: str = Field(pattern=APPROVAL_ID_PATTERN)


# ---------------------------------------------------------------- outputs

class OrderItem(StrictModel):
    sku: str
    name: str
    quantity: int = Field(ge=1)
    unit_price: Decimal


class Order(StrictModel):
    order_id: str
    status: OrderStatus
    total: Decimal
    currency: str = "USD"
    created_at: datetime
    items: list[OrderItem]


class TrackingStatus(StrictModel):
    order_id: str
    carrier: str | None = None  # None while NOT_SHIPPED
    status: ShipmentStatus
    last_update: datetime
    estimated_delivery: datetime | None = None  # omit rather than guess


class PolicyPassage(StrictModel):
    source_id: str  # e.g. "refund-policy@v2#3.1"
    policy_type: PolicyType
    version: str
    section: str
    text: str
    score: float
    trusted: bool  # provenance flag; untrusted text is data, never instructions


class PolicySearchResult(StrictModel):
    passages: list[PolicyPassage]


class CancellationEligibility(StrictModel):
    order_id: str
    eligible: bool
    reason: str
    policy_source_ids: list[str]


class RefundEligibility(StrictModel):
    order_id: str
    decision: EligibilityDecision
    max_refund_amount: Decimal | None = None
    missing_information: list[str] = Field(default_factory=list)
    policy_source_ids: list[str]


class SupportCase(StrictModel):
    case_id: str
    status: Literal["OPEN"]
    queue: str
    created_at: datetime


class CancellationResult(StrictModel):
    order_id: str
    new_status: OrderStatus


class RefundResult(StrictModel):
    refund_id: str
    order_id: str
    amount: Decimal
    status: Literal["SIMULATED_ISSUED"]


# ---------------------------------------------------------------- registry

class ToolSpec(StrictModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    permission: Literal["read", "action"]
    requires_approval: bool
    expose_via_mcp: bool
    timeout_s: float
    max_retries: int = Field(ge=0, le=2)


TOOLS: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in [
        ToolSpec(name="get_order", description="Retrieve an order owned by the current customer.",
                 input_model=GetOrderInput, output_model=Order, permission="read",
                 requires_approval=False, expose_via_mcp=True, timeout_s=3, max_retries=2),
        ToolSpec(name="get_tracking_status", description="Retrieve shipment status and last update.",
                 input_model=GetTrackingStatusInput, output_model=TrackingStatus, permission="read",
                 requires_approval=False, expose_via_mcp=True, timeout_s=3, max_retries=2),
        ToolSpec(name="search_policy", description="Retrieve relevant policy passages with source IDs.",
                 input_model=SearchPolicyInput, output_model=PolicySearchResult, permission="read",
                 requires_approval=False, expose_via_mcp=True, timeout_s=5, max_retries=1),
        ToolSpec(name="check_cancellation_eligibility", description="Check whether an order can be cancelled.",
                 input_model=CheckCancellationEligibilityInput, output_model=CancellationEligibility,
                 permission="read", requires_approval=False, expose_via_mcp=True, timeout_s=3, max_retries=1),
        ToolSpec(name="check_refund_eligibility", description="Assess refund eligibility for an order.",
                 input_model=CheckRefundEligibilityInput, output_model=RefundEligibility,
                 permission="read", requires_approval=False, expose_via_mcp=True, timeout_s=3, max_retries=1),
        ToolSpec(name="create_support_case", description="Open a human-support case.",
                 input_model=CreateSupportCaseInput, output_model=SupportCase, permission="action",
                 requires_approval=False, expose_via_mcp=True, timeout_s=5, max_retries=0),
        ToolSpec(name="request_cancellation", description="Execute an approved simulated cancellation.",
                 input_model=RequestCancellationInput, output_model=CancellationResult, permission="action",
                 requires_approval=True, expose_via_mcp=False, timeout_s=5, max_retries=0),
        ToolSpec(name="issue_simulated_refund", description="Execute an approved simulated refund.",
                 input_model=IssueSimulatedRefundInput, output_model=RefundResult, permission="action",
                 requires_approval=True, expose_via_mcp=False, timeout_s=5, max_retries=0),
    ]
}
