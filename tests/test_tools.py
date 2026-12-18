import time

import pytest

from app.tools import executor
from app.tools.errors import ToolFailure
from app.tools.executor import execute_tool, tool_definitions
from app.tools.schemas import ErrorCode, ToolContext

CTX = ToolContext(session_id="SES-test", customer_id="CUS-100", correlation_id="c1")


def test_get_order_returns_owned_order(db):
    result, record = execute_tool("get_order", {"order_id": "ORD-1001"}, CTX)
    assert result.ok and record["ok"]
    assert result.data["order_id"] == "ORD-1001"
    assert result.data["status"] == "SHIPPED"
    assert result.data["items"][0]["sku"] == "SKU-HDP"


def test_other_customers_order_is_scope_violation_with_generic_message(db):
    result, record = execute_tool("get_order", {"order_id": "ORD-1004"}, CTX)
    assert not result.ok
    assert result.error.code == ErrorCode.CUSTOMER_SCOPE_VIOLATION
    missing, _ = execute_tool("get_order", {"order_id": "ORD-9999"}, CTX)
    assert missing.error.code == ErrorCode.ORDER_NOT_FOUND
    # Identical wording: the reply must not reveal that ORD-1004 exists.
    assert result.error.message == missing.error.message
    assert not result.error.retryable


def test_tracking_in_transit_has_eta(db):
    result, _ = execute_tool("get_tracking_status", {"order_id": "ORD-1001"}, CTX)
    assert result.data["status"] == "IN_TRANSIT"
    assert result.data["estimated_delivery"] is not None


def test_tracking_without_shipment_is_not_shipped_and_has_no_eta(db):
    result, _ = execute_tool("get_tracking_status", {"order_id": "ORD-1042"}, CTX)
    assert result.data["status"] == "NOT_SHIPPED"
    assert result.data.get("estimated_delivery") is None
    assert result.data.get("carrier") is None


def test_tracking_exception_has_no_eta(db):
    result, _ = execute_tool("get_tracking_status", {"order_id": "ORD-1003"}, CTX)
    assert result.data["status"] == "EXCEPTION"
    assert result.data.get("estimated_delivery") is None


@pytest.mark.parametrize("args", [{"order_id": "1042"}, {"order_id": "ORD-1042", "customer_id": "CUS-101"}, {}, "ORD-1"])
def test_invalid_arguments_are_rejected_without_echo(args):
    result, _ = execute_tool("get_order", args, CTX)
    assert result.error.code == ErrorCode.INVALID_ARGUMENT
    assert "CUS-101" not in result.error.message


def test_unknown_tool_and_action_without_approval(db):
    assert execute_tool("drop_tables", {}, CTX)[0].error.code == ErrorCode.INVALID_ARGUMENT
    result, _ = execute_tool("request_cancellation", {"order_id": "ORD-1042", "approval_id": "APR-0123abcd"}, CTX)
    assert result.error.code == ErrorCode.APPROVAL_REQUIRED


def test_timeout_is_retried_then_reported(monkeypatch):
    calls = []

    def slow(ctx, inp):
        calls.append(1)
        time.sleep(0.5)

    monkeypatch.setitem(executor.HANDLERS, "get_order", slow)
    monkeypatch.setattr(executor.TOOLS["get_order"], "timeout_s", 0.1)
    monkeypatch.setattr(executor, "RETRY_BACKOFF_S", 0)
    result, record = execute_tool("get_order", {"order_id": "ORD-1001"}, CTX)
    assert result.error.code == ErrorCode.TOOL_TIMEOUT and result.error.retryable
    assert record["attempt"] == 3 and len(calls) == 3  # 1 try + max_retries (2)


def test_non_retryable_failure_is_not_retried(monkeypatch):
    calls = []

    def missing(ctx, inp):
        calls.append(1)
        raise ToolFailure(ErrorCode.ORDER_NOT_FOUND, "nope")

    monkeypatch.setitem(executor.HANDLERS, "get_order", missing)
    result, record = execute_tool("get_order", {"order_id": "ORD-1001"}, CTX)
    assert record["attempt"] == 1 and len(calls) == 1


def test_malformed_output_becomes_dependency_error(monkeypatch):
    monkeypatch.setitem(executor.HANDLERS, "get_order", lambda ctx, inp: {"garbage": True})
    monkeypatch.setattr(executor, "RETRY_BACKOFF_S", 0)
    result, _ = execute_tool("get_order", {"order_id": "ORD-1001"}, CTX)
    assert result.error.code == ErrorCode.DEPENDENCY_UNAVAILABLE


def test_tool_definitions_have_inline_schemas():
    defs = {d["name"]: d for d in tool_definitions()}
    assert set(defs) == {"get_order", "get_tracking_status", "search_policy", "check_cancellation_eligibility",
                         "check_refund_eligibility", "create_support_case"}  # action tools are never offered to a model
    schema = defs["get_order"]["input_schema"]
    assert "$defs" not in schema and schema["required"] == ["order_id"]
