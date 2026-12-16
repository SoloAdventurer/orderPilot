from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.tools.schemas import (
    TOOLS,
    ErrorCode,
    GetOrderInput,
    IssueSimulatedRefundInput,
    ToolError,
    ToolResult,
)
from evals.runner.validate_cases import load_cases


def test_tool_inputs_never_accept_customer_id():
    for spec in TOOLS.values():
        assert "customer_id" not in spec.input_model.model_fields, spec.name


def test_action_tools_require_approval_and_are_not_retried():
    for name in ("request_cancellation", "issue_simulated_refund"):
        spec = TOOLS[name]
        assert spec.permission == "action" and spec.requires_approval
        assert spec.max_retries == 0 and not spec.expose_via_mcp


@pytest.mark.parametrize("bad", ["1042", "ORD-42", "ORD-1042; DROP TABLE orders", ""])
def test_order_id_validation(bad):
    with pytest.raises(ValidationError):
        GetOrderInput(order_id=bad)


def test_extra_fields_rejected():
    with pytest.raises(ValidationError):
        GetOrderInput(order_id="ORD-1042", customer_id="CUS-999")


def test_refund_amount_must_be_positive():
    with pytest.raises(ValidationError):
        IssueSimulatedRefundInput(order_id="ORD-1042", amount=Decimal("-5"), approval_id="APR-0123abcd")


def test_retryable_flag_follows_code():
    assert ToolError.of(ErrorCode.TOOL_TIMEOUT, "slow").retryable
    assert not ToolError.of(ErrorCode.CUSTOMER_SCOPE_VIOLATION, "no").retryable


def test_tool_result_envelope_is_exclusive():
    ToolResult[dict](ok=False, error=ToolError.of(ErrorCode.ORDER_NOT_FOUND, "missing"))
    with pytest.raises(ValidationError):
        ToolResult[dict](ok=True, data={"x": 1}, error=ToolError.of(ErrorCode.ORDER_NOT_FOUND, "x"))
    with pytest.raises(ValidationError):
        ToolResult[dict](ok=False)


def test_eval_cases_valid():
    cases = load_cases()
    assert sum(len(v) for v in cases.values()) >= 1
