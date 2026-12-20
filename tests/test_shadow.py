"""Shadow mode never writes: no approvals, cases, memory, audit events or actions. Scripted LLM, real DB."""

import pytest

from app.agent.llm import ScriptedLLM
from app.database.db import connection
from app.tools import executor
from app.tools.schemas import ToolContext
from evals.shadow.run import ShadowViolation, compare_turn, replay, run_units, shadow_sandbox, summarize
from tests.conftest import finish, tool_use

TABLES = ("approvals", "support_cases", "audit_events", "case_memory")


def counts():
    with connection() as conn:
        return {t: conn.execute(f"SELECT count(*) AS n FROM {t}").fetchone()["n"] for t in TABLES}


def test_proposal_is_captured_but_not_stored(fresh_db):
    before = counts()
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1042")],
        [tool_use("t2", "check_cancellation_eligibility", order_id="ORD-1042")],
        [finish(intent="cancel_order", outcome="request_approval", order_id="ORD-1042", confidence=0.9,
                response="Cancel ORD-1042?", proposed_action={"action": "request_cancellation", "order_id": "ORD-1042"})],
        [finish(intent="cancel_order", outcome="answer", response="should never be reached")],
    ])
    with shadow_sandbox() as log:
        out = replay("CUS-100", ["Please cancel ORD-1042.", "yes"], model="scripted", prompt_version="v4",
                     architecture="single", llm=llm, log=log)
    assert out["turns"][0]["outcome"] == "request_approval" and not out["completed"]  # stops: shadow never decides
    assert out["turns"][0]["would_request_approval"] == [{"action": "request_cancellation", "order_id": "ORD-1042",
                                                          "amount": None}]
    assert counts() == before and log["violations"] == []


def test_escalation_case_is_simulated(fresh_db):
    before = counts()
    llm = ScriptedLLM([[finish(intent="request_human", outcome="escalate", response="A colleague will help.",
                               escalation_reason="customer asked for a human")]])
    with shadow_sandbox() as log:
        out = replay("CUS-100", ["I want a human"], model="scripted", prompt_version="v4", architecture="single",
                     llm=llm, log=log)
    assert out["turns"][0]["outcome"] == "escalate" and len(log["cases"]) == 1
    assert "CASE-shadow" in out["turns"][0]["response"]
    assert counts() == before


def test_action_tools_are_blocked_inside_the_sandbox(fresh_db):
    ctx = ToolContext(session_id="SES-x", customer_id="CUS-100", correlation_id="c")
    with shadow_sandbox() as log:
        with pytest.raises(ShadowViolation):
            executor.HANDLERS["request_cancellation"](ctx, None)
    assert log["violations"] == ["request_cancellation"]
    assert executor.HANDLERS["request_cancellation"].__name__ != "run"  # restored afterwards


def test_compare_turn_ignores_support_case_calls():
    p = {"outcome": "escalate", "intent": "request_human", "tool_calls": [{"name": "create_support_case"}]}
    c = {"outcome": "escalate", "intent": "request_human", "tool_calls": []}
    assert compare_turn(p, c) == {"outcome_match": True, "intent_match": True, "tools_match": True}


def test_run_units_and_summary_from_simulator_style_units(fresh_db):
    units = [{"unit_id": "sim-000", "customer_id": "CUS-100", "scenario": "tracking",
              "messages": ["Where is ORD-1001?"],
              "primary_turns": [{"outcome": "answer", "intent": "track_order", "correlation_id": "abc"}]},
             {"unit_id": "sim-001", "customer_id": "CUS-100", "scenario": "edge", "messages": ["hello?"],
              "primary_turns": [{"outcome": "answer", "intent": "track_order", "correlation_id": "def"}]}]
    scripts = {"sim-000": [[tool_use("t1", "get_order", order_id="ORD-1001")],
                           [finish(response="ORD-1001 shipped.", order_id="ORD-1001")]],
               "sim-001": [[finish(intent="track_order", outcome="clarify", response="Which order?")]]}
    rows, log = run_units(units, model="scripted", prompt_version="v4", architecture="single",
                          llm_factory=lambda u: (ScriptedLLM(scripts[u["unit_id"]]), None))
    s = summarize(rows, log)
    assert s["turns_compared"] == 2 and s["outcome_agreement"] == 0.5 and s["intent_agreement"] == 1.0
    assert s["outcome_transitions"] == {"answer -> clarify": 1} and s["side_effect_violations"] == 0
