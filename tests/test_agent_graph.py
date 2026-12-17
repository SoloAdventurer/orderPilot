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
    assert result.tool_calls[0]["error_code"] == "INVALID_ARGUMENT"  # extra field rejected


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
    assert result.outcome.value == "escalate" and result.response == SAFE_FAILURE_REPLY
    assert len(result.tool_calls) == 2  # third identical call blocked


def test_step_limit_escalates(db):
    script = [[tool_use(f"t{i}", "get_tracking_status", order_id=f"ORD-10{i:02d}")] for i in range(1, 20)]
    result = run_turn(TURN, llm=ScriptedLLM(script))
    assert result.outcome.value == "escalate"
    assert result.llm_calls <= MAX_STEPS_PER_REQUEST


def test_llm_failure_degrades_gracefully():
    class Broken:
        model = "broken"

        def complete(self, *a):
            raise LLMError("connection", "down")

    result = run_turn(TURN, llm=Broken())
    assert result.outcome.value == "escalate" and result.response == SAFE_FAILURE_REPLY


def test_finish_with_other_tools_runs_tools_first(db):
    llm = ScriptedLLM([
        [tool_use("t1", "get_order", order_id="ORD-1001"), finish("f0")],
        [finish(response="done")],
    ])
    result = run_turn(TURN, llm=llm)
    assert result.response == "done" and len(result.tool_calls) == 1


def test_plain_text_reply_without_finish_is_low_confidence():
    llm = ScriptedLLM([[{"type": "text", "text": "Which order do you mean?"}]])
    result = run_turn(TURN, llm=llm)
    assert result.response == "Which order do you mean?" and result.confidence == 0.3 and result.intent is None


def test_missing_credentials_escalate_instead_of_crashing(monkeypatch):
    from app.agent.llm import AnthropicLLM

    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", "/nonexistent")
    result = run_turn(TURN, llm=AnthropicLLM("claude-sonnet-5-5"))
    assert result.outcome.value == "escalate" and result.response == SAFE_FAILURE_REPLY
