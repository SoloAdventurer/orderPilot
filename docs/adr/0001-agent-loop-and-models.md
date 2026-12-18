# ADR-0001: Agent loop shape and default models

- **Status:** accepted (Day 1). Revisit after the Day 4 two-model comparison.
- **Date:** 2026-12-16
- **Owner:** M2

## Context
The spec suggests separate graph nodes for classification, retrieval and decision. Each separate LLM node adds a model round-trip, and the latency target is under 8 s for ordinary requests. We also need structured output (intent, outcome, confidence) for evals and the UI, and hard limits on loops (C5).

## Options considered
| Option | LLM calls for a tracking request | Notes |
|---|---|---|
| A. `classify_request` LLM node, then deterministic routing, then a responder LLM node | 2 + tools | Clear routing, but an extra round-trip and two prompts to maintain |
| B. One tool-using LLM node looping with a `run_tools` node; the model ends with a structured `finish` call | 3 (get_order, tracking, finish) | One prompt; intent/outcome come from `finish`; guards live in code |

## Decision
Option B. The graph is `load_session_context → decide_next_step ⇄ run_tools → compose_response`.

- **Guards in code, not the prompt:** max 8 LLM steps, max 6 tool calls, loop guard (identical call more than twice), escalation on repeated retryable tool failure or LLM error.
- **Structured result:** the `finish` tool carries intent, outcome, response, confidence, order ID and policy sources. A plain-text reply without `finish` is kept but marked low-confidence (0.3) with no intent, so evals count it as an intent miss.
- **Identity:** tools never take `customer_id`; the executor builds `ToolContext` from the session.
- **Day 2 update:** the loop now runs `decide_next_step → validate_action → run_tools`, and every escalation passes through `create_escalation`, which opens a support case if the model didn't. `validate_action` enforces the guards before any tool runs (schema, approval-gated tools, loop guard, tool cap). Tools are discovered and called over MCP (`docs/mcp.md`). This keeps the spec's node roles without adding LLM round-trips.
- **Models:** default `claude-sonnet-5-5` at effort `medium`, with server-side refusal fallbacks (`fallbacks: "default"`). Candidate B for the C2 comparison is `claude-haiku-4-5` (cheapest, fastest Claude). For a cross-provider comparison at similar size, `OpenAICompatLLM` also runs `deepseek-flash` (vs Haiku) and `deepseek-v4-pro` (vs Sonnet) through their OpenAI-compatible APIs; `make_llm` picks the adapter from the model-name prefix.
- **Day 4 update (cost):** the default model is now `deepseek-flash` (~$0.002/case vs ~$0.021 for Sonnet on prompt v2/v3), and all further development, simulator traffic and reported runs use it. Candidate B for the C2 comparison is `deepseek-v4-pro`. The earlier Claude runs stay in `evals/results/` as historical comparisons; the Claude adapter is kept but optional.

## Consequences
- A tracking request costs 3 LLM calls. If measured p50 latency misses 8 s, try effort `low`, or allow parallel `get_order` + `get_tracking_status` in one step.
- Intent accuracy depends on the model calling `finish`; this is measured in evals rather than assumed.
- Option A stays available for the Day 5 single- vs two-role ablation (C8).
