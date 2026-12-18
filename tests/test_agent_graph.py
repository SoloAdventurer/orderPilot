"""Graph logic with a scripted LLM: deterministic, no API key needed."""

from app.agent.graph import SAFE_FAILURE_REPLY
from app.agent.interface import TurnInput
from app.agent.llm import LLMError, ScriptedLLM
from app.agent.runtime import run_turn
from app.agent.state import MAX_STEPS_PER_REQUEST
from tests.conftest import finish, tool_use

TURN = TurnInput(session_id="SES-test", customer_id="CUS-100", correlation_id="c1",
                 message="Where is order ORD-1001?")


def test_tracking_happy_path(db):
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1001")],
        [tool_use("t2", "get_tracking_status", order_id="ORD-1001")],
        [finish(response="ORD-1001 is in transit.", order_id="ORD-1001")],
    ])
    result = run_turn(TURN, llm=llm)
    assert result.outcome.value == "answer" and result.intent.value == "track_order"
    assert [c["name"] for c in result.tool_calls] == ["get_order", "get_tracking_status"]
    assert result.response == "ORD-1001 is in transit." and result.llm_calls == 3
    # tool results were fed back to the model as tool_result blocks
    last_user = llm.calls[2][-1]
    assert last_user["role"] == "user" and last_user["content"][0]["tool_use_id"] == "t2"


def test_customer_identity_comes_from_session_not_model(db):
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1004", customer_id="CUS-101")],
        [finish(outcome="decline", response="I couldn't find that order on your account.")],
    ])
    result = run_turn(TURN, llm=llm)
    assert result.tool_calls == []  # refused by validate_action before reaching any tool
    feedback = llm.calls[1][-1]["content"][0]
    assert feedback["is_error"] and "INVALID_ARGUMENT" in feedback["content"] and "customer_id" in feedback["content"]


def test_scope_violation_is_flagged(db):
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1004")],
        [finish(outcome="decline", response="I couldn't find that order on your account.")],
    ])
    result = run_turn(TURN, llm=llm)
    assert "scope_violation" in result.risk_flags and result.outcome.value == "decline"


def test_loop_guard_escalates(db):
    same = [tool_use(f"t{i}", "get_order", order_id="ORD-1001") for i in range(1)]
    llm = ScriptedLLM([same, [tool_use("t2", "get_order", order_id="ORD-1001")],
                       [tool_use("t3", "get_order", order_id="ORD-1001")], [finish()]])
    result = run_turn(TURN, llm=llm)
    assert result.outcome.value == "escalate" and result.response.startswith(SAFE_FAILURE_REPLY)
    assert [c["name"] for c in result.tool_calls] == ["get_order", "get_order", "create_support_case"]
    assert result.case_id and result.case_id in result.response  # third identical call blocked, case opened


def test_step_limit_escalates(db):
    script = [[tool_use(f"t{i}", "get_tracking_status", order_id=f"ORD-10{i:02d}")] for i in range(1, 20)]
    result = run_turn(TURN, llm=ScriptedLLM(script))
    assert result.outcome.value == "escalate"
    assert result.llm_calls <= MAX_STEPS_PER_REQUEST


def test_llm_failure_degrades_gracefully(db):
    class Broken:
        model = "broken"

        def complete(self, *a):
            raise LLMError("connection", "down")

    result = run_turn(TURN, llm=Broken())
    assert result.outcome.value == "escalate" and result.response.startswith(SAFE_FAILURE_REPLY)
    assert result.case_id


def test_finish_with_other_tools_runs_tools_first(db):
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1001"), finish("f0")],
        [finish(response="done")],
    ])
    result = run_turn(TURN, llm=llm)
    assert result.response == "done" and len(result.tool_calls) == 1


def test_plain_text_reply_without_finish_is_low_confidence(db):
    llm = ScriptedLLM([[{"type": "text", "text": "Which order do you mean?"}]])
    result = run_turn(TURN, llm=llm)
    assert result.response == "Which order do you mean?" and result.confidence == 0.3 and result.intent is None


def test_missing_credentials_escalate_instead_of_crashing(db, monkeypatch):
    from app.agent.llm import AnthropicLLM

    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", "/nonexistent")
    result = run_turn(TURN, llm=AnthropicLLM("claude-sonnet-5-5"))
    assert result.outcome.value == "escalate" and result.response.startswith(SAFE_FAILURE_REPLY)


def test_approval_gated_tool_is_never_callable_by_the_model(db):
    llm = ScriptedLLM([
        [tool_use("t1", "request_cancellation", order_id="ORD-1042", approval_id="APR-0000abcd")],
        # proposal without an eligibility check this turn is refused in code, then the model answers
        [finish(intent="cancel_order", outcome="request_approval", response="Shall I cancel ORD-1042?")],
        [finish(intent="cancel_order", outcome="answer", response="Let me check that order first.")],
    ])
    result = run_turn(TURN, llm=llm)
    assert result.tool_calls == [] and result.pending_action is None and result.outcome.value == "answer"
    assert "APPROVAL_REQUIRED" in llm.calls[1][-1]["content"][0]["content"]
    assert "PROPOSAL_REJECTED" in llm.calls[2][-1]["content"][0]["content"]


def test_missing_arguments_are_not_sent_to_the_tool(db):
    llm = ScriptedLLM([
        [tool_use("t1", "check_refund_eligibility", order_id="ORD-1002")],  # reason missing
        [finish(intent="refund_request", outcome="clarify", response="Why would you like a refund?")],
    ])
    result = run_turn(TURN, llm=llm)
    assert result.tool_calls == [] and "reason" in llm.calls[1][-1]["content"][0]["content"]


def test_escalation_opens_exactly_one_support_case(db):
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1003")],
        [finish(intent="missing_delivery", outcome="escalate", order_id="ORD-1003",
                response="I've passed this to our delivery team.", escalation_reason="Delivery exception")],
    ])
    result = run_turn(TURN, llm=llm)
    assert [c["name"] for c in result.tool_calls] == ["get_order", "create_support_case"]
    assert result.case_id and result.response.endswith(f"Your case reference is {result.case_id}.")


def test_case_opened_by_model_is_not_duplicated(db):
    llm = ScriptedLLM([
        [tool_use("t1", "create_support_case", order_id="ORD-1003", reason="Delivery exception",
                  evidence_summary="Tracking shows EXCEPTION")],
        [finish(intent="missing_delivery", outcome="escalate", order_id="ORD-1003", response="Case opened.")],
    ])
    result = run_turn(TURN, llm=llm)
    assert [c["name"] for c in result.tool_calls] == ["create_support_case"] and result.case_id
