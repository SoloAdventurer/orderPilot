"""LangGraph orchestration (spec section 6).

    load_session_context -> decide_next_step --tool calls--> validate_action --ok--> run_tools
                                 ^      |                          |                   |
                                 |      |                          +--all refused------+--> decide_next_step
                                 |      +--escalate--> create_escalation --> compose_response -> END
                                 |      +--finish------------------------------^
                                 +------------------------------------------------ run_tools

decide_next_step asks the LLM what to do. validate_action applies code-level checks
before anything runs: tool exists over MCP, approval-gated tools are never callable
by the model, arguments match the schema (no call with missing arguments), loop guard
and per-request tool cap. run_tools executes the approved calls through the MCP
gateway. create_escalation guarantees that every escalation leaves a support case.
compose_response turns the model's `finish` call (or a guard trip) into the outcome.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Literal

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field, ValidationError

from app.agent.llm import LLM, LLMError
from app.agent.mcp_gateway import McpToolGateway, get_gateway
from app.agent.state import (
    LOOP_GUARD_REPEATS,
    MAX_STEPS_PER_REQUEST,
    MAX_TOOL_CALLS_PER_REQUEST,
    AgentState,
    Intent,
    Outcome,
    RiskFlag,
)
from app.observability.telemetry import escalations_total, guard_blocks_total, llm_span, traced_node
from app.tools.schemas import ORDER_ID_PATTERN, TOOLS, ToolContext

FINISH = "finish"
SAFE_FAILURE_REPLY = (
    "Sorry, I can't complete this right now because one of our systems isn't responding. "
    "I've flagged it for a member of our support team, who will follow up with you."
)
NO_CASE_REPLY = (
    "Sorry, I can't complete this right now because one of our systems isn't responding, and I couldn't "
    "open a support case either. Please try again in a few minutes."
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
            "policy_sources": {"type": "array", "items": {"type": "string"},
                               "description": "source_id of every policy passage or eligibility rule you relied on."},
            "escalation_reason": {"type": ["string", "null"]},
        },
        "required": ["intent", "outcome", "response", "confidence"],
        "additionalProperties": False,
    },
}


def _signature(call: dict[str, Any]) -> str:
    return call["name"] + json.dumps(call["input"], sort_keys=True, default=str)


def _finish(state: AgentState) -> FinishArgs | None:
    try:
        return FinishArgs.model_validate(state["finish"]) if state.get("finish") else None
    except ValidationError:
        return None


def _tool_result(call_id: str, content: str, is_error: bool) -> dict[str, Any]:
    return {"type": "tool_result", "tool_use_id": call_id, "content": content, "is_error": is_error}


def build_graph(llm: LLM, system_prompt: str, gateway: McpToolGateway | None = None):
    gateway = gateway or get_gateway()
    mcp_tools = gateway.tool_definitions()
    available = {t["name"] for t in mcp_tools}
    tools = mcp_tools + [FINISH_TOOL]

    def ctx_of(state: AgentState) -> ToolContext:
        return ToolContext(session_id=state["session_id"], customer_id=state["customer_id"],
                           correlation_id=state["correlation_id"], faults=state.get("faults") or {})

    def load_session_context(state: AgentState) -> dict[str, Any]:
        history = [{"role": t["role"], "content": t["content"]} for t in state.get("messages", [])]
        return {
            "llm_messages": history,
            "tool_results": [],
            "tool_feedback": [],
            "risk_flags": [],
            "pending_tool_calls": [],
            "finish": None,
            "case_id": None,
            "escalation_case_failed": False,
            "step_count": 0,
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def decide_next_step(state: AgentState) -> dict[str, Any]:
        if state["step_count"] >= MAX_STEPS_PER_REQUEST:
            return {"pending_tool_calls": [], "risk_flags": state["risk_flags"] + [RiskFlag.REPEATED_TOOL_FAILURE]}
        try:
            provider = "anthropic" if llm.model.startswith("claude") else llm.model.split("-")[0]
            with llm_span(llm.model, provider) as usage:
                resp = llm.complete(system_prompt, state["llm_messages"], tools)
                usage(resp.input_tokens, resp.output_tokens)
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

    def validate_action(state: AgentState) -> dict[str, Any]:
        """Code-level checks on every proposed call; refused calls never reach a tool."""
        flags = list(state["risk_flags"])
        seen = Counter(_signature({"name": r["name"], "input": r["arguments"]}) for r in state["tool_results"])
        budget = MAX_TOOL_CALLS_PER_REQUEST - len(state["tool_results"])
        approved, refused = [], []
        for call in state["pending_tool_calls"]:
            name = call["name"]
            reason = None
            if name == FINISH:
                reason = "Ignored: call finish on its own, after you have read the tool results."
            elif name not in available:
                spec = TOOLS.get(name)
                reason = ("APPROVAL_REQUIRED: this action runs only after the customer approves it."
                          if spec and spec.requires_approval else f"ACTION_NOT_ALLOWED: unknown tool '{name[:40]}'.")
            elif seen[_signature(call)] >= LOOP_GUARD_REPEATS:
                reason = "LOOP_GUARD: this exact call was already made. Do not repeat it."
                flags.append(RiskFlag.REPEATED_TOOL_FAILURE)
            elif budget <= 0:
                reason = "TOOL_LIMIT: no more tool calls allowed this turn. Call finish."
            else:
                try:
                    TOOLS[name].input_model.model_validate(call["input"])
                except ValidationError as exc:
                    fields = sorted({".".join(str(p) for p in e["loc"]) or "input" for e in exc.errors()})
                    reason = f"INVALID_ARGUMENT: fix or ask the customer for: {', '.join(fields)}. Tool not called."
            if reason:
                refused.append(_tool_result(call["id"], reason, True))
                guard_blocks_total.add(1, {"guard": reason.split(":")[0].lower()})
            else:
                approved.append(call)
                seen[_signature(call)] += 1
                budget -= 1
        update: dict[str, Any] = {"pending_tool_calls": approved, "risk_flags": list(dict.fromkeys(flags))}
        if approved:
            update["tool_feedback"] = refused
        else:  # nothing to run: hand the refusals straight back to the model
            update["tool_feedback"] = []
            update["llm_messages"] = state["llm_messages"] + [{"role": "user", "content": refused}]
        return update

    def run_tools(state: AgentState) -> dict[str, Any]:
        ctx = ctx_of(state)
        records = list(state["tool_results"])
        flags = list(state["risk_flags"])
        case_id = state.get("case_id")
        blocks = list(state.get("tool_feedback") or [])
        for call in state["pending_tool_calls"]:
            result, record = gateway.call(call["name"], call["input"], ctx)
            records.append(record)
            if result.ok and call["name"] == "create_support_case":
                case_id = result.data["case_id"]
            retryable_failures = sum(1 for r in records if r["name"] == call["name"] and not r["ok"]
                                     and r["error_code"] in {"TOOL_TIMEOUT", "DEPENDENCY_UNAVAILABLE"})
            if retryable_failures >= 2:
                flags.append(RiskFlag.REPEATED_TOOL_FAILURE)
            if record["error_code"] == "CUSTOMER_SCOPE_VIOLATION":
                flags.append(RiskFlag.SCOPE_VIOLATION)
            blocks.append(_tool_result(call["id"], result.model_dump_json(exclude_none=True), not result.ok))
        return {
            "llm_messages": state["llm_messages"] + [{"role": "user", "content": blocks}],
            "tool_results": records,
            "tool_feedback": [],
            "risk_flags": list(dict.fromkeys(flags)),
            "pending_tool_calls": [],
            "case_id": case_id,
        }

    def create_escalation(state: AgentState) -> dict[str, Any]:
        """Every escalation hands off to a human: open a support case unless one exists already."""
        finish = _finish(state)
        flags = [f.value for f in state["risk_flags"]]
        escalations_total.add(1, {"reason": next((f for f in flags if f in {"repeated_tool_failure", "low_confidence"}),
                                                 "agent_decision")})
        if state.get("case_id"):
            return {}
        order_id = finish.order_id if finish else None
        if order_id is not None and not re.match(ORDER_ID_PATTERN, order_id):
            order_id = None
        errors = sorted({f"{r['name']}:{r['error_code']}" for r in state["tool_results"] if not r["ok"]})
        reason = (finish.escalation_reason if finish and finish.escalation_reason
                  else "Automatic escalation: " + (", ".join(flags) or "agent requested human review"))
        # Structured facts only; no customer message text.
        evidence = (f"intent={finish.intent.value if finish else 'unknown'}; risk_flags={flags or 'none'}; "
                    f"tool_errors={errors or 'none'}; correlation_id={state['correlation_id']}")
        result, record = gateway.call("create_support_case", {"order_id": order_id, "reason": reason[:200],
                                                              "evidence_summary": evidence}, ctx_of(state))
        return {
            "tool_results": state["tool_results"] + [record],
            "case_id": result.data["case_id"] if result.ok else None,
            "escalation_case_failed": not result.ok,
        }

    def compose_response(state: AgentState) -> dict[str, Any]:
        flags = set(state["risk_flags"])
        finish = _finish(state)
        case_id = state.get("case_id")
        if flags & _ESCALATING_FLAGS:
            reply = NO_CASE_REPLY if state.get("escalation_case_failed") else SAFE_FAILURE_REPLY
            if case_id:
                reply += f" Your case reference is {case_id}."
            return {"outcome": Outcome.ESCALATE, "final_response": reply,
                    "intent": finish.intent if finish else None, "confidence": 0.2,
                    "order_id": finish.order_id if finish else None, "retrieved_policy_sources": []}
        if finish is None:
            # Model replied in plain text without calling finish: keep the reply, mark low confidence.
            return {"outcome": Outcome.ANSWER if state.get("final_response") else Outcome.ESCALATE,
                    "final_response": state.get("final_response") or SAFE_FAILURE_REPLY,
                    "intent": None, "confidence": 0.3, "order_id": None, "retrieved_policy_sources": []}
        reply = finish.response
        if finish.outcome == Outcome.ESCALATE and case_id and case_id not in reply:
            reply += f" Your case reference is {case_id}."
        if finish.outcome == Outcome.ESCALATE and state.get("escalation_case_failed"):
            reply = NO_CASE_REPLY
        return {"outcome": finish.outcome, "final_response": reply, "intent": finish.intent,
                "confidence": finish.confidence, "order_id": finish.order_id,
                "retrieved_policy_sources": finish.policy_sources}

    def route_after_decide(state: AgentState) -> Literal["validate_action", "create_escalation", "compose_response"]:
        if state["pending_tool_calls"]:
            return "validate_action"
        finish = _finish(state)
        escalating = (set(state["risk_flags"]) & _ESCALATING_FLAGS
                      or (finish and finish.outcome == Outcome.ESCALATE)
                      or (finish is None and not state.get("final_response")))  # nothing usable to say
        if escalating:
            return "create_escalation"
        return "compose_response"

    def route_after_validate(state: AgentState) -> Literal["run_tools", "decide_next_step", "create_escalation"]:
        if set(state["risk_flags"]) & _ESCALATING_FLAGS:
            return "create_escalation"
        return "run_tools" if state["pending_tool_calls"] else "decide_next_step"

    def route_after_tools(state: AgentState) -> Literal["decide_next_step", "create_escalation"]:
        return "create_escalation" if set(state["risk_flags"]) & _ESCALATING_FLAGS else "decide_next_step"

    g = StateGraph(AgentState)
    for node in (load_session_context, decide_next_step, validate_action, run_tools, create_escalation,
                 compose_response):
        g.add_node(node.__name__, traced_node(node.__name__)(node))
    g.add_edge(START, "load_session_context")
    g.add_edge("load_session_context", "decide_next_step")
    g.add_conditional_edges("decide_next_step", route_after_decide)
    g.add_conditional_edges("validate_action", route_after_validate)
    g.add_conditional_edges("run_tools", route_after_tools)
    g.add_edge("create_escalation", "compose_response")
    g.add_edge("compose_response", END)
    return g.compile()
