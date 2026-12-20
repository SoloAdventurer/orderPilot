"""Case memory (docs/memory.md): write rules, customer isolation, expiry, deletion."""

import uuid

from app.agent import runtime
from app.agent.interface import TurnInput
from app.agent.llm import ScriptedLLM
from app.database.db import admin_connection, connection
from app.memory import case_memory
from tests.conftest import finish, tool_use

# The injected block's header; prompts v3+ also have a static "# Case memory" section explaining it.
MEMORY_BLOCK = "# Case memory (facts"


def turn(message, customer_id="CUS-100", session_id="SES-memory000001"):
    return TurnInput(session_id=session_id, customer_id=customer_id, correlation_id=uuid.uuid4().hex,
                     message=message)


def escalate_ord_1003():
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1003")],
        [finish(intent="missing_delivery", outcome="escalate", order_id="ORD-1003", response="Passed to our team.",
                escalation_reason="Delivery exception")],
    ])
    return runtime.run_turn(turn("ORD-1003 is stuck"), llm=llm)


def test_case_memory_is_written_and_read_back_for_the_same_customer(fresh_db):
    case_id = escalate_ord_1003().case_id
    facts = case_memory.load("CUS-100")
    assert any(case_id in f and "ORD-1003" in f for f in facts)

    llm = ScriptedLLM([[finish(intent="request_human", response=f"Your case is {case_id}.")]])
    runtime.run_turn(turn("any news on my case?", session_id="SES-memory000002"), llm=llm)
    assert MEMORY_BLOCK in llm.systems[0] and case_id in llm.systems[0]


def test_memory_never_crosses_customers(fresh_db):
    case_id = escalate_ord_1003().case_id
    assert case_memory.load("CUS-101") == []
    llm = ScriptedLLM([[finish(intent="request_human", response="Which case?")]])
    runtime.run_turn(turn("any news on my case?", customer_id="CUS-101", session_id="SES-memory000003"), llm=llm)
    assert MEMORY_BLOCK not in llm.systems[0] and case_id not in llm.systems[0]


def test_unverified_orders_are_not_remembered(fresh_db):
    # ORD-1004 belongs to CUS-101: the lookup fails, so CUS-100's memory must not mention it
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1004")],
        [finish(outcome="decline", order_id="ORD-1004", response="I couldn't find that order.")],
    ])
    runtime.run_turn(turn("where is ORD-1004"), llm=llm)
    assert not any("ORD-1004" in f for f in case_memory.load("CUS-100"))


def test_message_text_is_never_stored(fresh_db):
    escalate_ord_1003()
    with connection() as conn:
        rows = conn.execute("SELECT fact::text AS f FROM case_memory").fetchall()
    assert rows and not any("stuck" in r["f"] for r in rows)


def test_expired_memory_is_not_read_and_is_purged(fresh_db):
    escalate_ord_1003()
    with admin_connection() as conn:
        conn.execute("UPDATE case_memory SET expires_at = now() - interval '1 second'")
    assert case_memory.load("CUS-100") == []
    assert case_memory.purge_expired() >= 1


def test_forget_deletes_only_that_customers_memory(fresh_db):
    escalate_ord_1003()
    with connection() as conn:
        conn.execute("INSERT INTO case_memory (customer_id, session_id, order_id, kind, fact, expires_at) "
                     "VALUES ('CUS-101', 'SES-x', 'ORD-1004', 'order_discussed', '{}', now() + interval '1 day')")
    assert case_memory.forget("CUS-100") >= 1
    assert case_memory.load("CUS-100") == [] and len(case_memory.load("CUS-101")) == 1
