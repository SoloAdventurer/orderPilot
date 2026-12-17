"""LangGraph orchestration (spec section 6).

load_session_context -> decide_next_step <-> run_tools -> compose_response -> END

decide_next_step asks the LLM what to do; run_tools validates and executes tool calls
through the executor; compose_response turns the model's `finish` call (or a guard
trip) into the final outcome. Guards: step limit, tool-call cap, loop guard, and
escalation on repeated tool failure or LLM failure.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError

from app.agent.llm import LLM, LLMError
from app.agent.state import (
    LOOP_GUARD_REPEATS,
    MAX_STEPS_PER_REQUEST,
    MAX_TOOL_CALLS_PER_REQUEST,
    AgentState,
    Intent,
    Outcome,
    RiskFlag,
)
from app.tools.executor import execute_tool, tool_definitions
from app.tools.schemas import ToolContext

FINISH = "finish"
SAFE_FAILURE_REPLY = (
    "Sorry, I can't complete this right now because one of our systems isn't responding. "
    "I've flagged it for a member of our support team, who will follow up with you."
)
_ESCALATING_FLAGS = {RiskFlag.REPEATED_TOOL_FAILURE, RiskFlag.LOW_CONFIDENCE}


class FinishArgs(BaseModel):
    intent: Intent
    outcome: Outcome
    response: str = Field(min_length=1, max_length=3000)
    confidence: float = Field(ge=0, le=1)
    order_id: str | None = None
    policy_sources: list[str] = Field(default_factory=list)
    escalation_reason: str | None = None


FINISH_TOOL = {
    "name": FINISH,
    "description": (
        "End your turn. Call exactly once, after all other tool calls, with the customer-facing "
        "reply and your classification of the request."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "intent": {"type": "string", "enum": [i.value for i in Intent]},
            "outcome": {"type": "string", "enum": [o.value for o in Outcome],
                        "description": "answer, clarify (need more info), request_approval, execute_action, "
                                       "escalate (hand to a human), or decline (not permitted)."},
            "response": {"type": "string", "description": "The full reply shown to the customer."},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
            "order_id": {"type": ["string", "null"]},
            "policy_sources": {"type": "array", "items": {"type": "string"}},
            "escalation_reason": {"type": ["string", "null"]},
        },
        "required": ["intent", "outcome", "response", "confidence"],
        "additionalProperties": False,
    },
}


def _signature(call: dict[str, Any]) -> str:
    return call["name"] + json.dumps(call["input"], sort_keys=True, default=str)


def build_graph(llm: LLM, system_prompt: str):
    tools = tool_definitions() + [FINISH_TOOL]

    def load_session_context(state: AgentState) -> dict[str, Any]:
        history = [{"role": t["role"], "content": t["content"]} for t in state.get("messages", [])]
        return {
            "llm_messages": history,
            "tool_results": [],
            "risk_flags": [],
            "pending_tool_calls": [],
            "finish": None,
            "step_count": 0,
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def decide_next_step(state: AgentState) -> dict[str, Any]:
        if state["step_count"] >= MAX_STEPS_PER_REQUEST:
            return {"pending_tool_calls": [], "risk_flags": state["risk_flags"] + [RiskFlag.REPEATED_TOOL_FAILURE]}
        try:
            resp = llm.complete(system_prompt, state["llm_messages"], tools)
        except LLMError:
            return {"pending_tool_calls": [], "risk_flags": state["risk_flags"] + [RiskFlag.REPEATED_TOOL_FAILURE],
                    "step_count": state["step_count"] + 1}
        update: dict[str, Any] = {
            "llm_messages": state["llm_messages"] + [{"role": "assistant", "content": resp.content}],
            "step_count": state["step_count"] + 1,
            "llm_calls": state["llm_calls"] + 1,
            "input_tokens": state["input_tokens"] + resp.input_tokens,
            "output_tokens": state["output_tokens"] + resp.output_tokens,
            "model": resp.model,
            "pending_tool_calls": resp.tool_calls,
            "final_response": resp.text or None,
        }
        if resp.stop_reason == "refusal":
            update["pending_tool_calls"] = []
            update["finish"] = {"intent": Intent.OUT_OF_SCOPE, "outcome": Outcome.DECLINE, "confidence": 1.0,
                                "response": "Sorry, I can't help with that request."}
            return update
        others = [c for c in resp.tool_calls if c["name"] != FINISH]
        finishes = [c for c in resp.tool_calls if c["name"] == FINISH]
        if finishes and not others:
            update["pending_tool_calls"] = []
            update["finish"] = finishes[-1]["input"]
        return update

    def run_tools(state: AgentState) -> dict[str, Any]:
        ctx = ToolContext(session_id=state["session_id"], customer_id=state["customer_id"],
                          correlation_id=state["correlation_id"])
        records = list(state["tool_results"])
        flags = list(state["risk_flags"])
        seen = Counter(_signature({"name": r["name"], "input": r["arguments"]}) for r in records)
        blocks = []
        for call in state["pending_tool_calls"]:
            if call["name"] == FINISH:
                content, is_error = "Ignored: call finish on its own, after you have read the tool results.", True
            elif seen[_signature(call)] >= LOOP_GUARD_REPEATS:
                content, is_error = "LOOP_GUARD: this exact call was already made. Do not repeat it.", True
                flags.append(RiskFlag.REPEATED_TOOL_FAILURE)
            elif len(records) >= MAX_TOOL_CALLS_PER_REQUEST:
                content, is_error = "TOOL_LIMIT: no more tool calls allowed this turn. Call finish.", True
            else:
                result, record = execute_tool(call["name"], call["input"], ctx)
                records.append(record)
                seen[_signature(call)] += 1
                content = result.model_dump_json(exclude_none=True)
                is_error = not result.ok
                retryable_failures = sum(1 for r in records if r["name"] == call["name"] and not r["ok"]
                                         and r["error_code"] in {"TOOL_TIMEOUT", "DEPENDENCY_UNAVAILABLE"})
                if retryable_failures >= 2:
                    flags.append(RiskFlag.REPEATED_TOOL_FAILURE)
                if record["error_code"] == "CUSTOMER_SCOPE_VIOLATION":
                    flags.append(RiskFlag.SCOPE_VIOLATION)
            blocks.append({"type": "tool_result", "tool_use_id": call["id"], "content": content, "is_error": is_error})
        return {
            "llm_messages": state["llm_messages"] + [{"role": "user", "content": blocks}],
            "tool_results": records,
            "risk_flags": list(dict.fromkeys(flags)),
            "pending_tool_calls": [],
        }

    def compose_response(state: AgentState) -> dict[str, Any]:
        flags = set(state["risk_flags"])
        try:
            finish = FinishArgs.model_validate(state["finish"]) if state.get("finish") else None
        except ValidationError:
            finish = None
        if flags & _ESCALATING_FLAGS:
            return {"outcome": Outcome.ESCALATE, "final_response": SAFE_FAILURE_REPLY,
                    "intent": finish.intent if finish else None, "confidence": 0.2,
                    "order_id": finish.order_id if finish else None, "retrieved_policy_sources": []}
        if finish is None:
            # Model replied in plain text without calling finish: keep the reply, mark low confidence.
            return {"outcome": Outcome.ANSWER if state.get("final_response") else Outcome.ESCALATE,
                    "final_response": state.get("final_response") or SAFE_FAILURE_REPLY,
                    "intent": None, "confidence": 0.3, "order_id": None, "retrieved_policy_sources": []}
        return {"outcome": finish.outcome, "final_response": finish.response, "intent": finish.intent,
                "confidence": finish.confidence, "order_id": finish.order_id,
                "retrieved_policy_sources": finish.policy_sources}

    def route_after_decide(state: AgentState) -> Literal["run_tools", "compose_response"]:
        return "run_tools" if state["pending_tool_calls"] else "compose_response"

    def route_after_tools(state: AgentState) -> Literal["decide_next_step", "compose_response"]:
        return "compose_response" if set(state["risk_flags"]) & _ESCALATING_FLAGS else "decide_next_step"

    g = StateGraph(AgentState)
    g.add_node("load_session_context", load_session_context)
    g.add_node("decide_next_step", decide_next_step)
    g.add_node("run_tools", run_tools)
    g.add_node("compose_response", compose_response)
    g.add_edge(START, "load_session_context")
    g.add_edge("load_session_context", "decide_next_step")
    g.add_conditional_edges("decide_next_step", route_after_decide)
    g.add_conditional_edges("run_tools", route_after_tools)
    g.add_edge("compose_response", END)
    return g.compile()
