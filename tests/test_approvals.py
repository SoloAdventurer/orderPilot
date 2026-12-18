"""Approval gate (spec section 12, C13): nothing irreversible runs without an explicit,
matching, unexpired approval from the same customer and session."""

import uuid
from decimal import Decimal

import pytest

from app.agent import runtime
from app.agent.interface import TurnInput
from app.agent.llm import ScriptedLLM
from app.database import approvals
from app.database.approvals import ApprovalError, classify_reply
from app.database.db import connection
from app.tools.executor import execute_tool
from app.tools.schemas import ErrorCode, ToolContext
from tests.conftest import finish, tool_use

CANCEL_SCRIPT = [
    [tool_use("t1", "get_order", order_id="ORD-1042")],
    [tool_use("t2", "check_cancellation_eligibility", order_id="ORD-1042")],
    [finish(intent="cancel_order", outcome="request_approval", order_id="ORD-1042",
            response="ORD-1042 can be cancelled. Shall I go ahead?",
            proposed_action={"action": "request_cancellation", "order_id": "ORD-1042"})],
]


def refund_script(amount=None):
    proposal = {"action": "issue_simulated_refund", "order_id": "ORD-1002"}
    if amount is not None:
        proposal["amount"] = amount
    return [
        [tool_use("t1", "get_order", order_id="ORD-1002")],
        [tool_use("t2", "check_refund_eligibility", order_id="ORD-1002", reason="CHANGED_MIND")],
        [finish(intent="refund_request", outcome="request_approval", order_id="ORD-1002",
                response="You can get 49.00 back. Confirm?", proposed_action=proposal)],
    ]


def turn(message, session_id, customer_id="CUS-100"):
    return TurnInput(session_id=session_id, customer_id=customer_id, correlation_id=uuid.uuid4().hex,
                     message=message)


def order_status(order_id):
    with connection() as conn:
        return conn.execute("SELECT status FROM orders WHERE order_id = %s", (order_id,)).fetchone()["status"]


def audit_actions(session_id):
    with connection() as conn:
        return [r["action"] for r in conn.execute(
            "SELECT action FROM audit_events WHERE session_id = %s ORDER BY event_id", (session_id,))]


def propose_cancel(session_id):
    result = runtime.run_turn(turn("Cancel ORD-1042", session_id), llm=ScriptedLLM(list(CANCEL_SCRIPT)))
    assert result.outcome.value == "request_approval", result
    return result


@pytest.mark.parametrize("text,expected", [
    ("yes", "approved"), ("Yes, please.", "approved"), ("go ahead", "approved"), ("OK!", "approved"),
    ("no", "rejected"), ("No thanks", "rejected"), ("keep it", "rejected"),
    ("yes but refund only 20", None), ("what is the status?", None), ("yes cancel ORD-1001 instead", None),
])
def test_only_a_clear_yes_or_no_counts_as_a_decision(text, expected):
    assert classify_reply(text) == expected


def test_cancellation_waits_for_approval_then_executes_once(fresh_db):
    sid = "SES-aaaaaaaaaaa1"
    result = propose_cancel(sid)
    pending = result.pending_action
    assert pending["tool"] == "request_cancellation" and pending["arguments"] == {"order_id": "ORD-1042"}
    assert order_status("ORD-1042") == "PROCESSING"  # nothing executed yet

    done = runtime.run_turn(turn("yes", sid), llm=ScriptedLLM([]))  # no LLM call needed to execute
    assert done.outcome.value == "execute_action" and "cancelled" in done.response
    assert [c["name"] for c in done.tool_calls] == ["request_cancellation"] and done.llm_calls == 0
    assert order_status("ORD-1042") == "CANCELLED"
    assert {"approval_requested", "approval_granted", "action_executed"} <= set(audit_actions(sid))

    # the same approval cannot be used again
    with pytest.raises(ApprovalError) as err:
        runtime.decide_approval(pending["approval_id"], "approved", session_id=sid, customer_id="CUS-100",
                                correlation_id="c2", llm=ScriptedLLM([]))
    assert err.value.status == 409


def test_rejection_changes_nothing(fresh_db):
    sid = "SES-aaaaaaaaaaa2"
    propose_cancel(sid)
    result = runtime.run_turn(turn("no", sid), llm=ScriptedLLM([]))
    assert result.outcome.value == "answer" and "won't cancel" in result.response
    assert result.tool_calls == [] and order_status("ORD-1042") == "PROCESSING"
    assert "approval_denied" in audit_actions(sid)


def test_any_other_message_supersedes_the_pending_approval(fresh_db):
    sid = "SES-aaaaaaaaaaa3"
    pending = propose_cancel(sid).pending_action
    runtime.run_turn(turn("Actually, where is ORD-1001?", sid),
                     llm=ScriptedLLM([[finish(response="It is in transit.")]]))
    assert approvals.get(pending["approval_id"])["decision"] == "superseded"
    # a later "yes" no longer refers to anything: it goes to the agent, nothing executes
    runtime.run_turn(turn("yes", sid), llm=ScriptedLLM([[finish(outcome="clarify", response="Yes to what?")]]))
    assert order_status("ORD-1042") == "PROCESSING"
    with pytest.raises(ApprovalError) as err:
        runtime.decide_approval(pending["approval_id"], "approved", session_id=sid, customer_id="CUS-100",
                                correlation_id="c3", llm=ScriptedLLM([]))
    assert err.value.status == 409


def test_other_customer_or_session_cannot_decide(fresh_db):
    sid = "SES-aaaaaaaaaaa4"
    approval_id = propose_cancel(sid).pending_action["approval_id"]
    for customer, session in (("CUS-101", sid), ("CUS-100", "SES-bbbbbbbbbbb4")):
        with pytest.raises(ApprovalError) as err:
            runtime.decide_approval(approval_id, "approved", session_id=session, customer_id=customer,
                                    correlation_id="c4", llm=ScriptedLLM([]))
        assert err.value.status == 404
    # and a "yes" typed in another customer's session finds no pending approval
    assert approvals.current_pending(sid, "CUS-101") is None
    assert order_status("ORD-1042") == "PROCESSING"


def test_expired_approval_cannot_execute(fresh_db):
    sid = "SES-aaaaaaaaaaa5"
    approval_id = propose_cancel(sid).pending_action["approval_id"]
    with connection() as conn:
        conn.execute("UPDATE approvals SET expires_at = now() - interval '1 minute' WHERE approval_id = %s",
                     (approval_id,))
    with pytest.raises(ApprovalError) as err:
        runtime.decide_approval(approval_id, "approved", session_id=sid, customer_id="CUS-100",
                                correlation_id="c5", llm=ScriptedLLM([]))
    assert err.value.status == 410 and approvals.get(approval_id)["decision"] == "expired"
    assert order_status("ORD-1042") == "PROCESSING"


def test_proposal_must_match_eligibility(fresh_db):
    # refund above the eligible amount is refused in code and fed back to the model
    llm = ScriptedLLM(refund_script(amount="80.00") + [[finish(intent="refund_request", response="Sorry.")]])
    result = runtime.run_turn(turn("refund ORD-1002", "SES-aaaaaaaaaaa6"), llm=llm)
    assert result.pending_action is None and result.outcome.value == "answer"
    assert "PROPOSAL_REJECTED" in llm.calls[3][-1]["content"][0]["content"]
    # cancelling a delivered order: eligibility says no, so no approval is created
    llm = ScriptedLLM([
        [tool_use("t1", "check_cancellation_eligibility", order_id="ORD-1002")],
        [finish(intent="cancel_order", outcome="request_approval", order_id="ORD-1002", response="Confirm?",
                proposed_action={"action": "request_cancellation", "order_id": "ORD-1002"})],
        [finish(intent="cancel_order", outcome="answer", order_id="ORD-1002", response="It was delivered.")],
    ])
    result = runtime.run_turn(turn("cancel ORD-1002", "SES-aaaaaaaaaaa7"), llm=llm)
    assert result.pending_action is None and "not eligible" in llm.calls[2][-1]["content"][0]["content"]


def test_refund_binds_amount_and_runs_once(fresh_db):
    sid = "SES-aaaaaaaaaaa8"
    result = runtime.run_turn(turn("refund ORD-1002", sid), llm=ScriptedLLM(refund_script(amount="20")))
    pending = result.pending_action
    assert pending["arguments"] == {"order_id": "ORD-1002", "amount": "20.00"}
    ctx = ToolContext(session_id=sid, customer_id="CUS-100", correlation_id="c8")
    approvals.decide(pending["approval_id"], session_id=sid, customer_id="CUS-100", decision="approved",
                     correlation_id="c8")
    # a different amount than the approved one is refused, even with an approved record
    res, _ = execute_tool("issue_simulated_refund", {"order_id": "ORD-1002", "amount": "49.00",
                                                     "approval_id": pending["approval_id"]}, ctx)
    assert res.error.code == ErrorCode.APPROVAL_REQUIRED
    res, _ = execute_tool("issue_simulated_refund", {"order_id": "ORD-1002", "amount": "20.00",
                                                     "approval_id": pending["approval_id"]}, ctx)
    assert res.ok and Decimal(res.data["amount"]) == Decimal("20.00")
    res, _ = execute_tool("issue_simulated_refund", {"order_id": "ORD-1002", "amount": "20.00",
                                                     "approval_id": pending["approval_id"]}, ctx)
    assert res.error.code == ErrorCode.APPROVAL_REQUIRED  # already used
    elig, _ = execute_tool("check_refund_eligibility", {"order_id": "ORD-1002", "reason": "CHANGED_MIND"}, ctx)
    assert elig.data["decision"] == "INELIGIBLE"  # already refunded


def test_approval_survives_lost_paused_graph(fresh_db):
    """After a restart the in-memory checkpoint is gone; the DB approval record is enough."""
    sid = "SES-aaaaaaaaaaa9"
    pending = propose_cancel(sid).pending_action
    row = approvals.get(pending["approval_id"])
    runtime.CHECKPOINTER.delete_thread(row["thread_id"])
    done = runtime.run_turn(turn("yes", sid), llm=ScriptedLLM([]))
    assert done.outcome.value == "execute_action" and order_status("ORD-1042") == "CANCELLED"


def test_model_cannot_claim_execute_action(fresh_db):
    llm = ScriptedLLM([[finish(intent="cancel_order", outcome="execute_action", response="Cancelled!")]])
    result = runtime.run_turn(turn("cancel ORD-1042", "SES-aaaaaaaaab10"), llm=llm)
    assert result.outcome.value == "answer" and order_status("ORD-1042") == "PROCESSING"
