"""Entry points the API and eval runner call.

run_turn(TurnInput) handles one customer message. If the session has a pending approval
and the message is a clear yes/no, it is treated as the decision on that approval (the
only one the customer can be looking at); any other message supersedes it.
decide_approval(...) is the explicit path used by the UI's Approve/Reject buttons.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command

from app.agent.graph import build_graph, perform_decision
from app.agent.interface import TurnInput, TurnResult
from app.agent.llm import LLM, make_llm
from app.agent.state import Outcome
from app.config import get_settings
from app.database import approvals
from app.memory import case_memory
from app.tools.schemas import ToolContext

log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
RECURSION_LIMIT = 40  # LangGraph super-steps; the agent's own step limit (8) trips first
# Paused graphs (awaiting approval) live here. If the process restarts, the approval record in
# Postgres is still authoritative and the runtime falls back to perform_decision() directly.
# Only our own enums may be deserialized from a checkpoint (LangGraph's msgpack allow-list).
CHECKPOINTER = InMemorySaver(serde=JsonPlusSerializer(allowed_msgpack_modules=[
    ("app.agent.state", "Intent"), ("app.agent.state", "Outcome"), ("app.agent.state", "RiskFlag")]))


@lru_cache
def load_prompt(version: str) -> str:
    return (PROMPTS_DIR / version / "system.md").read_text(encoding="utf-8")


@lru_cache
def _default_graph(model: str, effort: str, prompt_version: str):
    return build_graph(make_llm(model, effort=effort), load_prompt(prompt_version), checkpointer=CHECKPOINTER)


def _graph(llm: LLM | None, model: str | None, prompt_version: str):
    if llm is not None:
        return build_graph(llm, load_prompt(prompt_version), checkpointer=CHECKPOINTER)
    settings = get_settings()
    return _default_graph(model or settings.active_model, settings.llm_effort, prompt_version)


def _drop_thread(thread_id: str | None) -> None:
    if thread_id:
        CHECKPOINTER.delete_thread(thread_id)


def _result(final: dict[str, Any], prompt_version: str, model: str) -> TurnResult:
    return TurnResult(
        response=final["final_response"],
        intent=final.get("intent"),
        outcome=final["outcome"],
        confidence=final.get("confidence"),
        order_id=final.get("order_id"),
        policy_sources=final.get("retrieved_policy_sources", []),
        tool_calls=final.get("tool_results", []),
        risk_flags=[f.value for f in final.get("risk_flags", [])],
        case_id=final.get("case_id"),
        pending_action=final.get("pending_action") if final.get("approval_status") == "pending" else None,
        approval_status=final.get("approval_status"),
        evidence=final.get("evidence", []),
        model=final.get("model") or model,
        prompt_version=prompt_version,
        llm_calls=final.get("llm_calls", 0),
        input_tokens=final.get("input_tokens", 0),
        output_tokens=final.get("output_tokens", 0),
    )


def run_turn(
    turn: TurnInput,
    *,
    llm: LLM | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> TurnResult:
    settings = get_settings()
    prompt_version = prompt_version or settings.prompt_version
    model_name = llm.model if llm else model or settings.active_model

    pending = approvals.current_pending(turn.session_id, turn.customer_id)
    if pending:
        decision = approvals.classify_reply(turn.message)
        if decision:
            return decide_approval(pending["approval_id"], decision, session_id=turn.session_id,
                                   customer_id=turn.customer_id, correlation_id=turn.correlation_id,
                                   llm=llm, model=model, prompt_version=prompt_version)
        # The conversation moved on: the old proposal can no longer be confirmed by a vague "yes".
        approvals.supersede_pending(turn.session_id, turn.correlation_id)
        _drop_thread(pending["thread_id"])

    graph = _graph(llm, model, prompt_version)
    thread_id = turn.correlation_id
    config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": thread_id}}
    final = graph.invoke(
        {
            "session_id": turn.session_id,
            "customer_id": turn.customer_id,
            "correlation_id": turn.correlation_id,
            "thread_id": thread_id,
            "faults": turn.faults,
            "memory": turn.memory if turn.memory is not None else _load_memory(turn.customer_id),
            "messages": turn.history + [{"role": "user", "content": turn.message}],
            "prompt_version": prompt_version,
        },
        config=config,
    )
    result = _result(final, prompt_version, model_name)
    if result.pending_action is None:
        _drop_thread(thread_id)  # finished: nothing to resume
    _remember(turn.customer_id, turn.session_id, result, final)
    return result


def decide_approval(
    approval_id: str,
    decision: str,
    *,
    session_id: str,
    customer_id: str,
    correlation_id: str,
    llm: LLM | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> TurnResult:
    """Record the decision (ownership/state/expiry checked under a row lock), then resume the
    paused graph so execute_action runs. Raises approvals.ApprovalError for the API to map."""
    settings = get_settings()
    prompt_version = prompt_version or settings.prompt_version
    row = approvals.decide(approval_id, session_id=session_id, customer_id=customer_id,
                           decision=decision, correlation_id=correlation_id)
    graph = _graph(llm, model, prompt_version)
    config = {"recursion_limit": RECURSION_LIMIT, "configurable": {"thread_id": row["thread_id"]}}
    pending = {"approval_id": row["approval_id"], "tool": row["action"], "arguments": row["parameters"]}
    snapshot = graph.get_state(config)
    if snapshot.next:
        before = snapshot.values
        final = graph.invoke(Command(resume={"decision": decision, "correlation_id": correlation_id}), config=config)
        # Report only what happened on this turn, not the proposing turn's calls.
        final["tool_results"] = final["tool_results"][len(before["tool_results"]):]
        final["evidence"] = final["evidence"][len(before["evidence"]):]
        final["case_id"] = final.get("case_id") if final.get("case_id") != before.get("case_id") else None
    else:  # paused graph lost (restart): the approval record is enough to act on
        log.warning("approval %s: no paused graph, executing from the approval record", approval_id)
        ctx = ToolContext(session_id=session_id, customer_id=customer_id, correlation_id=correlation_id)
        final = {"intent": None, "order_id": pending["arguments"]["order_id"], "risk_flags": [],
                 **perform_decision(pending, decision, ctx)}
        final["confidence"] = 1.0 if final["outcome"] == Outcome.EXECUTE_ACTION else 0.9
    _drop_thread(row["thread_id"])
    final["approval_status"] = decision
    final["pending_action"] = None
    final["llm_calls"] = final["input_tokens"] = final["output_tokens"] = 0  # no LLM call on this path
    result = _result(final, prompt_version, llm.model if llm else model or settings.active_model)
    _remember(customer_id, session_id, result, final, decision=decision, pending=pending)
    return result


def _load_memory(customer_id: str) -> list[str]:
    try:
        return case_memory.load(customer_id)
    except Exception:
        log.exception("case memory read failed")
        return []


def _remember(customer_id: str, session_id: str, result: TurnResult, final: dict[str, Any],
              decision: str | None = None, pending: dict[str, Any] | None = None) -> None:
    try:
        case_memory.remember_turn(
            customer_id=customer_id, session_id=session_id,
            intent=result.intent.value if result.intent else None, outcome=result.outcome.value,
            order_id=result.order_id, case_id=result.case_id, evidence=result.evidence,
            pending_action=pending, decision=decision, action_result=final.get("action_result"))
    except Exception:  # memory is best-effort; never fail the customer's turn over it
        log.exception("case memory write failed")
