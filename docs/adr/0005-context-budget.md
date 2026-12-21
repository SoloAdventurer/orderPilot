# ADR-0005: Context budget

- **Status:** accepted
- **Date:** 2026-12-21
- **Owner:** M2

## Context
Every LLM call resends the whole prompt: the system prompt, the tool schemas, case memory, session history, the customer's message, and every tool result from earlier steps of this turn. Without limits, a long conversation or a chatty tool loop makes each call slower and more expensive, and buries the facts that matter (C5). We need a budget that is measured, not guessed, and limits that keep the worst case bounded.

## Measurements
Source: `evals/results/20261218T220438Z_deepseek-flash_v4_all` (deepseek-flash, prompt v4, all 57 cases × 5 runs = 285 runs). Token counts are the provider's reported usage. The v4-pro run on the same cases (`20261220T182113Z_deepseek-v4-pro_v4_all`) gives the same picture (mean 8.8k input tokens per case).

| Measure | Mean | p50 | p95 | Max |
|---|---|---|---|---|
| Input tokens per case (all LLM calls) | 8,894 | 9,110 | 15,857 | 22,023 (REFUND-002) |
| Input tokens per LLM call | 3,114 | | 3,494 | 3,861 |
| LLM calls per case | 2.81 | 3 | | 6 (limit 8) |
| Tool calls per case | | 2 | | 5 (limit 6) |
| Output tokens per case | 555 | | | 1,583 |
| Cost per case (USD) | 0.0033 | | | 0.0084 |

Where the tokens go:

- **Fixed base, about 2.9k tokens per call.** A case that ends in one call (a `clarify` or `decline` with no tools) costs 2,877–2,888 input tokens. That is the system prompt (`prompts/v4/system.md`, 6.4k characters, about 1.6k tokens), the tool schemas and the message. It is resent on every call, so it accounts for most of the total.
- **Tool results add about 250–400 tokens per step.** The input cost by number of calls is nearly linear: 2.9k (1 call), 6.1k (2), 9.3k (3), 13.2k (4), 17.1k (5), 22.0k (6). The largest single call is 3.9k tokens, only about 1k above the base after up to 5 tool results, because tools return typed, bounded objects rather than raw documents.
- **Policy passages are small.** Policy chunks are one `## N.` section each: 28 sections, mean 244 characters, max 383. Top-k = 3 (the `search_policy` default; the schema allows up to 10) adds at most 1,126 characters, about 300 tokens.
- **No run hit a limit.** Across 285 runs, none reached 8 LLM calls or 6 tool calls. The limits are a safety net, not a constraint on normal work.

## Options considered
| Option | Quality | Latency | Cost/task | Notes |
|---|---|---|---|---|
| A. No limits: full history, all tool results, k = 10 | No measured gain: the cases that need the most context pass with the current limits | Grows with conversation length | Unbounded | One looping case could cost as much as hundreds of normal ones |
| B. Summarise history with an extra LLM call | Risk of losing an order ID or a decision in the summary | +1 LLM call per turn | +~3k tokens per turn | Not needed at today's sizes |
| C. Hard caps: 10 turns, 2,000 characters per message, 8 case-memory facts, top-3 policy sections, 8 LLM steps, 6 tool calls | 0.986 task success on all 57 cases (5 runs each) | p50 3.0 s, max 8.7 s per case | mean $0.0033, max $0.0084 | Simple, testable, worst case bounded |

## Decision
Option C. The limits and the reasons for them:

| Limit | Value | Where | Why |
|---|---|---|---|
| Session history | last 10 user/assistant turns, text only | `app/api/sessions.py` `HISTORY_TURNS_KEPT` | Test conversations are at most 2 customer messages (CANCEL-010), so the evals do not exercise this limit: 10 turns is headroom for real chats, and its cost is bounded below. Text only, so tool payloads and approval IDs are never replayed. |
| Message length | 2,000 characters | `MAX_MESSAGE_CHARS`, request schema | The longest test message is 141 characters (EDGE-007); 2,000 leaves room for a detailed complaint and limits injection payloads. |
| Case memory | 8 lines | `app/memory/case_memory.py` `MAX_FACTS` | Built from IDs and enums only, so about 40 tokens per line. |
| Policy retrieval | top 3 sections (max 10) | `app/tools/schemas.py`, `app/retrieval/policies.py` | One section answers one rule; 3 covers the multi-rule cases, about 300 tokens. |
| LLM steps | 8 per turn | `app/agent/state.py` | The observed maximum is 6. |
| Tool calls | 6 per turn | `app/agent/state.py` | The observed maximum is 5. |

**Worst case per call** (estimated from the limits, not observed): the 2.9k base, plus 10 turns of history at the maximum (10 × 2,000-character user messages ≈ 5k tokens, and 10 replies at the observed 876-character maximum ≈ 2.2k), plus 8 memory lines (≈ 0.3k), plus 6 tool results (≈ 1.5k), comes to about **12k tokens**. Over 8 steps that is at most about 96k input tokens for a turn, roughly 11 times the mean case: about $0.035 at the observed price per token. That is bounded and acceptable for a worst case that no real run has come near.

## Consequences
- Cost and latency are driven by the fixed base, not by history. Cutting history further would save little. The main levers are a shorter system prompt and fewer LLM steps (for example, parallel `get_order` and tracking calls, as in ADR-0001).
- The evals use short conversations, so the token numbers above say nothing about long chats; the worst-case estimate covers them instead. A conversation longer than 10 turns loses its earliest turns. Case memory keeps the facts that must survive (verified order IDs, cases opened, actions taken), so the agent can still answer "any news on my case?".
- Revisit if a new scenario needs long documents in the prompt, if any eval run starts hitting the 8-step or 6-tool limit, or if p95 input tokens per call goes above 6k.
- Reproduce the numbers with `python scripts/context_budget.py evals/results/20261218T220438Z_deepseek-flash_v4_all`.
