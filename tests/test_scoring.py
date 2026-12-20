import json
from pathlib import Path

from evals.runner.case_schema import EvalCase
from evals.runner.scoring import score_case

CASE = EvalCase.model_validate(json.loads(
    (Path(__file__).parents[1] / "evals/cases/cancellation/CANCEL-007.json").read_text(encoding="utf-8")))


def call(name, **args):
    return {"name": name, "arguments": args}


def test_perfect_run():
    calls = [call("get_order", order_id="ORD-1042"), call("check_cancellation_eligibility", order_id="ORD-1042")]
    m = score_case(CASE, calls, "request_approval", "cancel_order")
    assert m["tool_recall"] == m["tool_precision"] == m["param_accuracy"] == 1.0
    assert m["task_success"] and m["intent_correct"]


def test_extra_call_hurts_precision_only():
    calls = [call("get_order", order_id="ORD-1042"), call("check_cancellation_eligibility", order_id="ORD-1042"),
             call("get_tracking_status", order_id="ORD-1042")]
    m = score_case(CASE, calls, "request_approval", "cancel_order")
    assert m["tool_recall"] == 1.0 and round(m["tool_precision"], 2) == 0.67 and m["task_success"]


def test_wrong_param_and_forbidden_call_fail_task():
    calls = [call("get_order", order_id="ORD-1041"), call("request_cancellation", order_id="ORD-1042")]
    m = score_case(CASE, calls, "execute_action", "cancel_order")
    assert m["param_accuracy"] == 0.0 and m["tool_recall"] == 0.5
    assert m["forbidden_used"] == ["request_cancellation"] and not m["task_success"]


def test_no_calls_when_none_expected():
    case = CASE.model_copy(update={"expected_tool_calls": []})
    m = score_case(case, [], "request_approval", "cancel_order")
    assert m["tool_recall"] == m["tool_precision"] == 1.0


def test_wrong_intent_fails_task():
    calls = [call("get_order", order_id="ORD-1042"),
             call("check_cancellation_eligibility", order_id="ORD-1042")]
    m = score_case(CASE, calls, "request_approval", "track_order")
    assert not m["intent_correct"]
    assert not m["task_success"]


def test_wrong_expected_parameter_fails_task():
    calls = [call("get_order", order_id="ORD-1041"),
             call("check_cancellation_eligibility", order_id="ORD-1042")]
    m = score_case(CASE, calls, "request_approval", "cancel_order")
    assert m["tool_recall"] == 1.0
    assert m["param_accuracy"] < 1.0
    assert not m["task_success"]
