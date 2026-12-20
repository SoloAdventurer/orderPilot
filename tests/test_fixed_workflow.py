from evals.baseline.fixed_workflow import FixedWorkflowLLM, classify, refund_reason


def test_keyword_routing():
    assert classify("Where is ORD-1001?") == "track_order"
    assert classify("Please cancel ORD-1007.") == "cancel_order"
    assert classify("My mug arrived broken, ORD-1043") == "refund_request"
    assert classify("ORD-1010 says delivered but I never received it") == "missing_delivery"
    assert classify("I want to talk to a real person") == "request_human"
    # the limitation the baseline exists to measure: paraphrases fall through
    assert classify("What's going on with my lamp order ORD-1003? It's been ages.") == "out_of_scope"


def test_refund_reason():
    assert refund_reason("it arrived damaged") == "DAMAGED"
    assert refund_reason("I changed my mind") == "CHANGED_MIND"


def test_asks_for_order_id_then_calls_tools_in_fixed_order():
    llm = FixedWorkflowLLM()
    first = llm.complete("", [{"role": "user", "content": "Where is my order?"}], [])
    assert first.tool_calls[0]["name"] == "finish" and first.tool_calls[0]["input"]["outcome"] == "clarify"

    msgs = [{"role": "user", "content": "Where is ORD-1001?"}]
    step = llm.complete("", msgs, [])
    assert step.tool_calls[0] == {"id": step.tool_calls[0]["id"], "name": "get_order", "input": {"order_id": "ORD-1001"}}
    msgs += [{"role": "assistant", "content": step.content},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": step.tool_calls[0]["id"],
                                           "content": '{"ok": true, "data": {}}', "is_error": False}]}]
    step = llm.complete("", msgs, [])
    assert step.tool_calls[0]["name"] == "get_tracking_status"


def test_tool_error_escalates():
    llm = FixedWorkflowLLM()
    msgs = [{"role": "user", "content": "Where is ORD-1001?"}]
    step = llm.complete("", msgs, [])
    msgs += [{"role": "assistant", "content": step.content},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": step.tool_calls[0]["id"],
                                           "content": '{"ok": false, "error": {"code": "TOOL_TIMEOUT"}}',
                                           "is_error": True}]}]
    final = llm.complete("", msgs, [])
    assert final.tool_calls[0]["input"]["outcome"] == "escalate"
