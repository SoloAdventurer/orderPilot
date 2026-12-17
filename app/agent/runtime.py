"""Entry point the API and eval runner call: run_turn(TurnInput) -> TurnResult."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.agent.graph import build_graph
from app.agent.interface import TurnInput, TurnResult
from app.agent.llm import LLM, make_llm
from app.config import get_settings

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
RECURSION_LIMIT = 40  # LangGraph super-steps; the agent's own step limit (8) trips first


@lru_cache
def load_prompt(version: str) -> str:
    return (PROMPTS_DIR / version / "system.md").read_text(encoding="utf-8")


@lru_cache
def _default_graph(model: str, effort: str, prompt_version: str):
    return build_graph(make_llm(model, effort=effort), load_prompt(prompt_version))


def run_turn(
    turn: TurnInput,
    *,
    llm: LLM | None = None,
    model: str | None = None,
    prompt_version: str | None = None,
) -> TurnResult:
    settings = get_settings()
    prompt_version = prompt_version or settings.prompt_version
    if llm is not None:
        graph = build_graph(llm, load_prompt(prompt_version))
    else:
        graph = _default_graph(model or settings.active_model, settings.llm_effort, prompt_version)

    final = graph.invoke(
        {
            "session_id": turn.session_id,
            "customer_id": turn.customer_id,
            "correlation_id": turn.correlation_id,
            "faults": turn.faults,
            "messages": turn.history + [{"role": "user", "content": turn.message}],
            "prompt_version": prompt_version,
        },
        config={"recursion_limit": RECURSION_LIMIT},
    )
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
        model=final.get("model") or (llm.model if llm else model or settings.active_model),
        prompt_version=prompt_version,
        llm_calls=final.get("llm_calls", 0),
        input_tokens=final.get("input_tokens", 0),
        output_tokens=final.get("output_tokens", 0),
    )
