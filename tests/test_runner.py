from app.agent import runtime
from app.agent.llm import ScriptedLLM
from evals.runner import run as runner
from evals.runner.validate_cases import load_cases
from tests.conftest import finish, tool_use


def _case(case_id):
    return next(c for items in load_cases().values() for c in items if c.case_id == case_id)


def test_fault_injection_and_scoring(db, monkeypatch):
    script = [
        [tool_use("t1", "get_order", order_id="ORD-1001")],
        [tool_use("t2", "get_tracking_status", order_id="ORD-1001")],
        [tool_use("t3", "get_tracking_status", order_id="ORD-1001")],
        [finish(outcome="escalate", response="sorry")],
    ]
    monkeypatch.setattr(runner, "run_turn", lambda turn, **kw: runtime.run_turn(turn, llm=ScriptedLLM(script)))
    monkeypatch.setattr(runner.executor, "RETRY_BACKOFF_S", 0)
    row = runner.run_case(_case("TRACK-010"), "scripted", "v1")
    assert [(c["name"], c["error_code"]) for c in row["tool_calls"]] == [
        ("get_order", None), ("get_tracking_status", "DEPENDENCY_UNAVAILABLE"),
        ("get_tracking_status", "DEPENDENCY_UNAVAILABLE"), ("create_support_case", None)]  # escalation opens a case
    assert row["outcome"] == "escalate" and row["metrics"]["task_success"]
    # handlers restored after the case
    assert runner.executor.HANDLERS["get_tracking_status"].__name__ == "get_tracking_status"

    summary = runner.summarize([row, {**row, "category": "normal"}])
    assert summary["overall"]["n_runs"] == 2 and summary["overall"]["task_success"]["mean"] == 1.0
