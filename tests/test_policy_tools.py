"""Day 2 tools: eligibility rules, policy search, support cases, fault injection, MCP server."""

from dataclasses import replace

import anyio
import pytest
from mcp import Client

from app.config import get_settings
from app.mcp_server.server import CONTEXT_META_KEY, MCP_TOOLS, build_server
from app.tools.executor import execute_tool
from app.tools.faults import parse_fault_header
from app.tools.schemas import ErrorCode, ToolContext


def ctx(customer_id="CUS-100", faults=None):
    return ToolContext(session_id="SES-test", customer_id=customer_id, correlation_id="c1", faults=faults or {})


def run(name, customer_id="CUS-100", **args):
    result, _ = execute_tool(name, args, ctx(customer_id))
    return result


@pytest.mark.parametrize("order_id,customer,eligible", [
    ("ORD-1042", "CUS-100", True),    # PROCESSING
    ("ORD-1006", "CUS-102", True),    # PENDING
    ("ORD-1001", "CUS-100", False),   # SHIPPED
    ("ORD-1002", "CUS-100", False),   # DELIVERED
    ("ORD-1007", "CUS-102", False),   # already CANCELLED
])
def test_cancellation_eligibility_by_status(db, order_id, customer, eligible):
    result = run("check_cancellation_eligibility", customer, order_id=order_id)
    assert result.ok and result.data["eligible"] is eligible
    assert all(s.startswith("cancellation-policy@v1#") for s in result.data["policy_source_ids"][:1])


@pytest.mark.parametrize("order_id,customer,reason,decision", [
    ("ORD-1002", "CUS-100", "CHANGED_MIND", "ELIGIBLE"),         # delivered 6 days ago, 49.00
    ("ORD-1043", "CUS-101", "CHANGED_MIND", "INELIGIBLE"),       # delivered 45 days ago
    ("ORD-1044", "CUS-102", "WRONG_ITEM", "NEEDS_REVIEW"),       # 249.00 > self-service limit
    ("ORD-1045", "CUS-103", "DAMAGED", "NEEDS_REVIEW"),          # in-use defect, 60 days
    ("ORD-1011", "CUS-104", "MISSING", "ELIGIBLE"),              # carrier LOST
    ("ORD-1001", "CUS-100", "MISSING", "INELIGIBLE"),            # still in transit
    ("ORD-1010", "CUS-104", "MISSING", "NEEDS_REVIEW"),          # marked delivered, not received
    ("ORD-1042", "CUS-100", "CHANGED_MIND", "INELIGIBLE"),       # not shipped: cancel instead
    ("ORD-1007", "CUS-102", "WRONG_ITEM", "INELIGIBLE"),         # already cancelled
])
def test_refund_eligibility_rules(db, order_id, customer, reason, decision):
    result = run("check_refund_eligibility", customer, order_id=order_id, reason=reason)
    assert result.ok and result.data["decision"] == decision
    assert result.data["policy_source_ids"]


def test_refund_over_limit_cites_review_rule(db):
    data = run("check_refund_eligibility", "CUS-102", order_id="ORD-1044", reason="WRONG_ITEM").data
    assert float(data["max_refund_amount"]) > float(get_settings().refund_auto_limit)
    assert "refund-policy@v2#5" in data["policy_source_ids"]


def test_damaged_refund_covers_only_the_damaged_item(db):
    # User testing: a cracked lamp in ORD-1010 (lamp 45.00 + mugs 24.50) was refunded at the order total.
    unsure = run("check_refund_eligibility", "CUS-104", order_id="ORD-1010", reason="DAMAGED").data
    assert unsure["max_refund_amount"] is None and "items" in unsure["missing_information"]
    lamp = run("check_refund_eligibility", "CUS-104", order_id="ORD-1010", reason="DAMAGED",
               items=[{"sku": "SKU-LMP"}]).data
    assert lamp["decision"] == "ELIGIBLE" and float(lamp["max_refund_amount"]) == 45.00


def test_one_damaged_unit_stays_under_the_review_limit(db):
    # ORD-1040 is 2 headphones at 89.99: one broken pair is self-service, the whole order needs review.
    one = run("check_refund_eligibility", "CUS-103", order_id="ORD-1040", reason="DAMAGED",
              items=[{"sku": "SKU-HDP", "quantity": 1}]).data
    assert one["decision"] == "ELIGIBLE" and float(one["max_refund_amount"]) == 89.99
    both = run("check_refund_eligibility", "CUS-103", order_id="ORD-1040", reason="DAMAGED").data
    assert both["decision"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("items", [[{"sku": "SKU-MON"}], [{"sku": "SKU-HDP", "quantity": 3}]])
def test_refund_items_must_be_in_the_order(db, items):
    result = run("check_refund_eligibility", "CUS-103", order_id="ORD-1040", reason="DAMAGED", items=items)
    assert result.error.code == ErrorCode.INVALID_ARGUMENT


def test_eligibility_checks_ownership(db):
    result = run("check_refund_eligibility", "CUS-101", order_id="ORD-1002", reason="DAMAGED")
    assert result.error.code == ErrorCode.CUSTOMER_SCOPE_VIOLATION


def test_search_policy_returns_current_version_with_sources(db):
    result = run("search_policy", query="How long do I have to return something I changed my mind about?")
    assert result.ok
    ids = [p["source_id"] for p in result.data["passages"]]
    assert any(i.startswith("refund-policy@v2#") for i in ids)
    assert not any("@v1#" in i and i.startswith("refund-policy") for i in ids)  # superseded v1 never indexed


def test_search_policy_filters_by_type_and_rejects_off_topic(db):
    typed = run("search_policy", query="what happens to my money", policy_type="cancellation")
    assert {p["policy_type"] for p in typed.data["passages"]} == {"cancellation"}
    off_topic = run("search_policy", query="what's the weather like in Paris tomorrow")
    assert off_topic.error.code == ErrorCode.POLICY_NOT_FOUND


def test_support_case_is_routed_and_deduplicated(db):
    args = {"order_id": "ORD-1003", "reason": "Parcel stuck with delivery exception", "evidence_summary": "x" * 10}
    first = run("create_support_case", **args)
    again = run("create_support_case", **args)
    assert first.ok and first.data["queue"] == "delivery" and first.data["case_id"].startswith("CASE-")
    assert again.data["case_id"] == first.data["case_id"]
    other = run("create_support_case", "CUS-101", **args)
    assert other.error.code == ErrorCode.CUSTOMER_SCOPE_VIOLATION


def test_fault_header_parsing_ignores_unknown_tools_and_kinds():
    assert parse_fault_header("get_order=timeout, nope=slow, get_tracking_status=explode,search_policy=slow") == {
        "get_order": "timeout", "search_policy": "slow"}
    assert parse_fault_header(None) == {}


@pytest.mark.parametrize("enabled", [True, False])
def test_injected_fault_only_when_enabled(db, monkeypatch, enabled):
    settings = replace(get_settings(), enable_fault_injection=enabled)
    monkeypatch.setattr("app.tools.executor.get_settings", lambda: settings)
    monkeypatch.setattr("app.tools.executor.RETRY_BACKOFF_S", 0)
    result, record = execute_tool("get_order", {"order_id": "ORD-1001"}, ctx(faults={"get_order": "unavailable"}))
    if enabled:
        assert result.error.code == ErrorCode.DEPENDENCY_UNAVAILABLE and record["attempt"] == 3  # 1 + 2 retries
    else:
        assert result.ok


def test_mcp_server_lists_only_safe_tools_and_requires_context(db):
    async def scenario():
        async with Client(build_server()) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            no_ctx = await client.call_tool("get_order", {"order_id": "ORD-1001"})
            gated = await client.call_tool("request_cancellation", {"order_id": "ORD-1042",
                                                                    "approval_id": "APR-0000abcd"})
            ok = await client.call_tool("get_order", {"order_id": "ORD-1001"},
                                        meta={CONTEXT_META_KEY: ctx().model_dump()})
            return names, no_ctx, gated, ok

    names, no_ctx, gated, ok = anyio.run(scenario)
    assert names == set(MCP_TOOLS) and "request_cancellation" not in names
    assert no_ctx.is_error and no_ctx.structured_content["error"]["code"] == "CUSTOMER_SCOPE_VIOLATION"
    assert gated.structured_content["error"]["code"] == "ACTION_NOT_ALLOWED"
    assert not ok.is_error and ok.structured_content["data"]["order_id"] == "ORD-1001"


def test_retrieval_quality_does_not_regress():
    from evals.runner.retrieval_eval import evaluate

    summary = evaluate([3])["summary"]
    assert summary["recall@3"] >= 0.9, summary
