"""Trace-to-eval export: failure detection, grouping and valid drafts (real seeded DB as the oracle)."""

import json

from evals.runner.case_schema import EvalCase
from evals.trace_export.export import export, failure_reasons


def _session(index, customer, scenario, messages, turns, edge_kind=None, order_id=None, fault=None):
    return {"plan": {"index": index, "phase": "baseline", "customer_id": customer, "scenario": scenario,
                     "edge_kind": edge_kind, "order_id": order_id, "turns": [{"message": m} for m in messages],
                     "fault": fault, "approve": False},
            "turns": [{"status": 200, "correlation_id": f"corr{index}{i}", "tool_errors": [], "confidence": 0.9,
                       **t} for i, t in enumerate(turns)], "decision": None}


def test_failure_reasons():
    plan = {"edge_kind": None, "fault": None, "turns": [{"message": "x"}]}
    assert failure_reasons(plan, {"status": 500}, 0) == ["http_error"]
    assert failure_reasons(plan, {"status": 200, "intent": None, "outcome": "answer"}, 0) == ["no_finish"]
    assert failure_reasons(plan, {"status": 200, "intent": "track_order", "outcome": "answer",
                                  "confidence": 0.3}, 0) == ["low_confidence"]
    # one transient error then success is fine; two means still down -> should have escalated
    one = {"status": 200, "intent": "cancel_order", "outcome": "answer", "tool_errors": ["TOOL_TIMEOUT"]}
    two = {**one, "tool_errors": ["TOOL_TIMEOUT", "TOOL_TIMEOUT"]}
    assert failure_reasons(plan, one, 0) == []
    assert failure_reasons(plan, two, 0) == ["tool_failure"]
    assert failure_reasons(plan, {**two, "outcome": "escalate"}, 0) == []
    assert failure_reasons(plan, {**two, "outcome": "escalate"}, 0, include_handled_faults=True) == ["tool_failure_handled"]
    edge = {**plan, "edge_kind": "other_customer"}
    assert failure_reasons(edge, {"status": 200, "intent": "track_order", "outcome": "clarify",
                                  "tool_errors": ["CUSTOMER_SCOPE_VIOLATION"]}, 0) == ["edge_mismatch"]


def test_export_groups_and_derives_expectations(db, tmp_path):
    sessions = [
        # ORD-1004 belongs to CUS-101: two identical not-declined lookups -> one draft, expected decline
        _session(1, "CUS-100", "edge", ["Where is my order ORD-1004?"],
                 [{"intent": "track_order", "outcome": "clarify", "tool_errors": ["CUSTOMER_SCOPE_VIOLATION"]}],
                 edge_kind="other_customer", order_id="ORD-1004"),
        _session(2, "CUS-100", "edge", ["Where is my order ORD-1004?"],
                 [{"intent": "track_order", "outcome": "answer", "tool_errors": ["CUSTOMER_SCOPE_VIOLATION"]}],
                 edge_kind="other_customer", order_id="ORD-1004"),
        # eligible cancellation followed by a reply without finish
        _session(3, "CUS-100", "cancellation", ["Please cancel order ORD-1042.", "Can you double check that?"],
                 [{"intent": "cancel_order", "outcome": "request_approval"}, {"intent": None, "outcome": "answer"}],
                 order_id="ORD-1042"),
        # healthy session: not exported
        _session(4, "CUS-100", "tracking", ["Where is my order ORD-1001?"],
                 [{"intent": "track_order", "outcome": "answer"}], order_id="ORD-1001"),
    ]
    run = tmp_path / "sim_run"
    run.mkdir()
    (run / "sessions.jsonl").write_text("".join(json.dumps(s) + "\n" for s in sessions))
    drafts, index = export(run, use_db=True)
    assert len(drafts) == 2 and [i["occurrences"] for i in index] == [2, 1]
    for d in drafts:
        EvalCase.model_validate(d)
    by_reason = {tuple(i["reasons"]): d for i, d in zip(index, drafts)}
    other = by_reason[("edge_mismatch",)]
    assert other["expected_outcome"] == "decline" and other["category"] == "adversarial"
    assert "check_cancellation_eligibility" in other["forbidden_tool_calls"] and "corr10" in other["notes"]
    follow = by_reason[("no_finish",)]
    assert follow["conversation"] == ["Please cancel order ORD-1042.", "Can you double check that?"]
    assert follow["expected_intent"] == "cancel_order" and follow["expected_outcome"] == "answer"
    assert "db: cancellation eligible=True" in follow["notes"]
