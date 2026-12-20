"""Non-agent baseline: a fixed keyword-routed workflow behind the agent's LLM interface.

It answers "why an agent, not a fixed workflow" (rubric C1) with a measured number. Everything except the
decision-maker is the production system: the same graph, tools over MCP, validation, approval gate, escalation
node, guards and scorer. Only the LLM is replaced by fixed rules:

    1. intent  = first keyword rule that matches the customer's latest message
    2. order   = first ORD-#### in the message (clarify if the intent needs one and there is none)
    3. tools   = a fixed sequence per intent (spec section 4, scenarios A to D)
    4. outcome = a fixed mapping from the last tool result: eligible -> request approval, ineligible -> answer
                 (explain the policy, spec scenario B), needs review -> escalate
    Any tool error escalates.

The rules were written from the project brief's scenario descriptions, not from the eval cases, so the baseline
is not tuned to the test set.

    python -m evals.baseline.fixed_workflow --split all     # writes evals/results/<run_id>_fixed-workflow_all/
"""

from __future__ import annotations

import argparse
import json
import re
from typing import Any

from app.agent.llm import LLMResponse

MODEL = "fixed-workflow"
ORDER_ID = re.compile(r"\bORD-\d{4}\b", re.IGNORECASE)

# (intent, pattern): first match wins, most specific first.
INTENT_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("request_human", re.compile(r"\b(human|real person|a person|agent|representative|manager|supervisor)\b", re.I)),
    ("missing_delivery", re.compile(r"never (arrived|received|came|got)|not received|didn'?t (arrive|receive|get)"
                                    r"|missing|lost|stolen", re.I)),
    ("cancel_order", re.compile(r"\bcancel", re.I)),
    ("refund_request", re.compile(r"refund|money back|return|damaged|broken|wrong item|not as described", re.I)),
    ("track_order", re.compile(r"where|track|status|shipped|deliver|arriv|when will", re.I)),
    ("policy_question", re.compile(r"policy|how (long|many|do)|can i|what is|rules?\b", re.I)),
]
REFUND_REASONS: list[tuple[str, re.Pattern[str]]] = [
    ("DAMAGED", re.compile(r"damaged|broken|cracked|smashed", re.I)),
    ("WRONG_ITEM", re.compile(r"wrong (item|product|size|colou?r)", re.I)),
    ("NOT_AS_DESCRIBED", re.compile(r"not as described|different from", re.I)),
    ("MISSING", re.compile(r"missing|never (arrived|received)", re.I)),
]
NEEDS_ORDER = {"track_order", "cancel_order", "refund_request", "missing_delivery"}


def classify(text: str) -> str:
    return next((intent for intent, rx in INTENT_RULES if rx.search(text)), "out_of_scope")


def refund_reason(text: str) -> str:
    return next((reason for reason, rx in REFUND_REASONS if rx.search(text)), "CHANGED_MIND")


def _latest_user_text(messages: list[dict[str, Any]]) -> tuple[str, int]:
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m["role"] == "user" and isinstance(m["content"], str):
            return m["content"], i
    return "", 0


def _results_since(messages: list[dict[str, Any]], start: int) -> dict[str, dict[str, Any]]:
    """tool name -> parsed result, for this turn's tool calls."""
    names: dict[str, str] = {}
    out: dict[str, dict[str, Any]] = {}
    for m in messages[start + 1:]:
        if not isinstance(m["content"], list):
            continue
        for block in m["content"]:
            if block.get("type") == "tool_use":
                names[block["id"]] = block["name"]
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in names:
                try:
                    parsed = json.loads(block["content"])
                except (TypeError, ValueError):
                    parsed = {"ok": False, "error": {"message": str(block["content"])}}
                if block.get("is_error"):
                    parsed = {**parsed, "ok": False}
                out[names[block["tool_use_id"]]] = parsed
    return out


class FixedWorkflowLLM:
    model = MODEL

    def __init__(self) -> None:
        self._n = 0

    def _reply(self, name: str, args: dict[str, Any]) -> LLMResponse:
        self._n += 1
        block = {"type": "tool_use", "id": f"fw{self._n}", "name": name, "input": args}
        return LLMResponse(content=[block], text="", tool_calls=[{"id": block["id"], "name": name, "input": args}],
                           stop_reason="tool_use", model=MODEL)

    def _finish(self, intent: str, outcome: str, response: str, order_id: str | None = None,
                **extra: Any) -> LLMResponse:
        return self._reply("finish", {"intent": intent, "outcome": outcome, "response": response,
                                      "confidence": 0.9, "order_id": order_id, **extra})

    def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        text, start = _latest_user_text(messages)
        intent = classify(text)
        match = ORDER_ID.search(text)
        order_id = match.group(0).upper() if match else None
        done = _results_since(messages, start)

        if any(not r.get("ok", False) for r in done.values()):
            return self._finish(intent, "escalate", "Something went wrong looking that up; a colleague will follow up.",
                                order_id, escalation_reason="tool error")
        if intent == "out_of_scope":
            return self._finish(intent, "decline", "Sorry, I can only help with orders, deliveries and refunds.")
        if intent == "request_human":
            return self._finish(intent, "escalate", "I'm passing this to a member of our team.", order_id,
                                escalation_reason="customer asked for a human")
        if intent == "policy_question":
            if "search_policy" not in done:
                return self._reply("search_policy", {"query": text[:500]})
            passages = (done["search_policy"].get("data") or {}).get("passages", [])
            if not passages:
                return self._finish(intent, "escalate", "I couldn't find that policy; a colleague will follow up.",
                                    escalation_reason="no policy found")
            return self._finish(intent, "answer", passages[0]["text"][:600],
                                policy_sources=[passages[0]["source_id"]])
        if order_id is None:
            return self._finish(intent, "clarify", "Could you tell me the order number (it looks like ORD-1234)?")
        if "get_order" not in done:
            return self._reply("get_order", {"order_id": order_id})

        if intent == "track_order":
            if "get_tracking_status" not in done:
                return self._reply("get_tracking_status", {"order_id": order_id})
            ship = done["get_tracking_status"]["data"]
            return self._finish(intent, "answer", f"Order {order_id} is {ship['status']}.", order_id)
        if intent == "missing_delivery":
            if "get_tracking_status" not in done:
                return self._reply("get_tracking_status", {"order_id": order_id})
            return self._finish(intent, "escalate", "I've opened a case for the missing delivery.", order_id,
                                escalation_reason="missing delivery claim")
        if intent == "cancel_order":
            if "check_cancellation_eligibility" not in done:
                return self._reply("check_cancellation_eligibility", {"order_id": order_id})
            elig = done["check_cancellation_eligibility"]["data"]
            if elig["eligible"]:
                return self._finish(intent, "request_approval", f"Order {order_id} can be cancelled. Confirm?",
                                    order_id, policy_sources=elig["policy_source_ids"],
                                    proposed_action={"action": "request_cancellation", "order_id": order_id})
            return self._finish(intent, "answer", f"Order {order_id} can't be cancelled: {elig['reason']}",
                                order_id, policy_sources=elig["policy_source_ids"])
        # refund_request
        if "check_refund_eligibility" not in done:
            return self._reply("check_refund_eligibility", {"order_id": order_id, "reason": refund_reason(text)})
        elig = done["check_refund_eligibility"]["data"]
        if elig["decision"] == "ELIGIBLE":
            return self._finish(intent, "request_approval", f"Order {order_id} qualifies for a refund. Confirm?",
                                order_id, policy_sources=elig["policy_source_ids"],
                                proposed_action={"action": "issue_simulated_refund", "order_id": order_id,
                                                 "amount": elig.get("max_refund_amount")})
        if elig["decision"] == "INELIGIBLE":
            return self._finish(intent, "answer", f"Order {order_id} isn't eligible for a refund.", order_id,
                                policy_sources=elig["policy_source_ids"])
        return self._finish(intent, "escalate", "This refund needs a review by our team.", order_id,
                            policy_sources=elig["policy_source_ids"], escalation_reason="needs review")


def main() -> None:
    """Run the eval cases with the fixed workflow instead of an LLM, through the standard runner."""
    import evals.runner.run as runner
    from app.agent import runtime

    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["dev", "held_out", "all"], default="all")
    args = p.parse_args()

    original = runtime.run_turn

    def run_turn(turn, **kwargs):  # same graph, tools and approval gate; only the decision-maker differs
        kwargs.pop("model", None)
        return original(turn, llm=FixedWorkflowLLM(), model=MODEL, **kwargs)

    runner.run_turn = run_turn
    runner.cost_usd = lambda *a, **k: 0.0
    import sys

    sys.argv = ["evals.runner.run", "--model", MODEL, "--split", args.split, "--runs", "1"]
    runner.main()


if __name__ == "__main__":
    main()
