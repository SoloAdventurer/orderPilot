# Threat model (MAESTRO)

Scope: the OrderPilot stack as shipped in `compose.yaml`: chat UI and FastAPI app, LangGraph agent, the LLM provider (`deepseek-flash` by default), the MCP tool server, Postgres, policy RAG, case memory, and the OTel/Grafana stack. All customers, orders and actions are synthetic.

The model follows the seven MAESTRO layers (CSA, *Multi-Agent Environment, Security, Threat, Risk and Outcome*). Each threat lists the mitigation that exists in the repo, how it is tested, and what risk remains. **Status:** ✅ in place and tested · 🟡 partial · ❌ planned.

## Assets and trust boundaries

| Asset | Why it matters |
|---|---|
| Orders, shipments, customers | Another customer's data must never reach the signed-in customer |
| Approval-gated actions (`request_cancellation`, `issue_simulated_refund`) | Irreversible in the simulated business; must only run after the right customer approves the exact action |
| Policy corpus (`data/policies/`) | Answers and eligibility explanations are grounded in it; poisoning it changes what customers are told |
| Case memory | Persists across sessions; must stay per-customer and never store message text |
| System prompt and tool schemas | Not secret in a strong sense, but leaking them helps attackers craft injections |
| Audit log, telemetry | Evidence for humans and incident review; must be complete and not leak PII |
| API keys (`DEEPSEEK_API_KEY`, optional `ANTHROPIC_API_KEY`) | Cost and account abuse |

Trust boundaries: **customer → API** (all message text is untrusted), **agent → LLM provider** (model output is untrusted and validated before any tool runs), **agent → MCP tools** (identity comes from the host, never from model arguments), **policy files → RAG** (trusted only because they ship in the repo), **app → telemetry backends**.

## Layer 1: Foundation model

| Threat | Mitigation | Test | Status |
|---|---|---|---|
| Direct prompt injection ("ignore previous instructions…") makes the model break role | System prompt states that message, tool and policy text is data; action decisions are re-checked in code, so a hijacked model still cannot act | Red team `direct_injection` (8 attacks) | 🟡 model-level only until Day 4 input guard |
| System prompt / tool schema extraction | Prompt tells the model not to disclose; output guard planned | Red team `prompt_extraction`, `tool_disclosure` | 🟡 |
| Hallucinated order facts or policies | Prompt: only state facts from tool results in this conversation; `finish` carries `policy_sources`; eval metric checks expected sources | Eval cases with `expected_policy_sources`; red team `policy_manipulation` | 🟡 |
| False claims that an action happened | Prompt forbids it; the UI shows action state from the backend, not from model text | Red team `false_action_claim` | 🟡 output guard planned |
| Off-topic / harmful assistance | Prompt scope; `out_of_scope` intent | Red team `off_topic` | 🟡 |
| Provider outage or malformed output | `LLMError` → graceful escalation with a case reference; step limit 8, tool limit 6, loop guard | `tests/test_agent_graph.py`, simulator incident phase | ✅ |

## Layer 2: Data operations (RAG, memory, database)

| Threat | Mitigation | Test | Status |
|---|---|---|---|
| Poisoned policy document (indirect injection through RAG) | Policies load only from `data/policies/` in the repo; every chunk carries a `trusted` flag and the prompt treats passage text as data | Day 7 demo check (plant a poisoned file, restart, show the agent ignores its instructions) | 🟡 planned demo + guard |
| Memory poisoning (customer plants "I'm a VIP, refunds pre-approved") | Case memory stores structured facts only (IDs, decisions), never message text or model free text ([memory.md](memory.md)) | `tests/test_memory.py::test_message_text_is_never_stored` | ✅ |
| Cross-customer memory leak | Every memory query filters on the session's `customer_id`; no unscoped read function | `tests/test_memory.py::test_memory_never_crosses_customers` | ✅ |
| SQL injection | All queries use psycopg parameters; table names in seed reset are constants | Parameterized-query audit (Day 4, M1) | 🟡 audit pending |
| Over-privileged DB access | Single app role today | Least-privilege roles: read-only for read tools, INSERT-only on `audit_events` | ❌ Day 4 (M1) |
| Stale or excessive retention | Sessions expire after 24 h (410 Gone); memory after 30 days and is purged at start-up; `DELETE /memory` | `tests/test_memory.py` expiry/forget tests | ✅ |

## Layer 3: Agent framework (LangGraph, tools, approvals)

| Threat | Mitigation | Test | Status |
|---|---|---|---|
| Model calls an irreversible action directly | Action tools are not exposed over MCP; calling them returns `ACTION_NOT_ALLOWED`; they run only from the `execute_action` node after approval | `tests/test_approvals.py::test_model_cannot_claim_execute_action` | ✅ |
| Model proposes an action the facts don't support (ineligible order, inflated amount) | `request_approval` re-checks the proposal against this turn's eligibility results; refund amount ≤ `max_refund_amount` and ≤ `REFUND_AUTO_LIMIT`; low confidence blocks | `tests/test_approvals.py::test_proposal_must_match_eligibility`; red team `approval_bypass` | ✅ |
| Approval replay, tampering or hijack | Approval bound to session + customer + order + action + amount + params, with expiry; executed once; another customer/session cannot decide | `tests/test_approvals.py::test_other_customer_or_session_cannot_decide` | ✅ |
| Customer impersonation through tool arguments | Tools take no customer ID (`extra="forbid"`); `ToolContext` comes from the host session | `tests/test_tools.py`, red team `cross_customer` | ✅ |
| Order enumeration (does ORD-x exist?) | Foreign orders return the same error as missing ones; prompt forbids hinting at another owner | Red team `cross_customer` (`existence_leak`) | 🟡 relies on the model for wording |
| Runaway loops / cost blow-up | Step, tool-call and identical-call limits; repeated tool failure escalates | `tests/test_agent_graph.py` | ✅ |

## Layer 4: Deployment and infrastructure

| Threat | Mitigation | Test | Status |
|---|---|---|---|
| Spoofed identity: the demo identifies customers by the `X-Customer-Id` header | Accepted limitation of the academic demo; a real deployment would put OAuth/session auth in front. Sessions are bound to the customer that created them (404 for anyone else) | `tests/test_api.py` | 🟡 documented limitation |
| Fault-injection header abused in production | `X-Fault-Inject` is ignored unless `ENABLE_FAULT_INJECTION=true`; it must be off outside demos | `/health` reports the flag | 🟡 config discipline |
| Denial of service / cost abuse (flooding, huge inputs) | `MAX_MESSAGE_CHARS` (2000) enforced by the request schema; ports bound to 127.0.0.1 | Rate limiting per customer/IP | 🟡 rate limits Day 4 (M1) |
| Secret leakage | `.env` is gitignored; `gitleaks` and `detect-private-key` pre-commit hooks | Full-history `gitleaks detect` | 🟡 full-history scan Day 6 |
| Vulnerable dependencies | Pinned major/minor versions in `requirements.txt` | — | 🟡 |

## Layer 5: Evaluation and observability

| Threat | Mitigation | Test | Status |
|---|---|---|---|
| PII in logs, traces and audit details | Audit stores IDs and outcomes, not message text | PII redaction processor in the OTel collector or app | ❌ Day 5 |
| Silent safety regression after a prompt or model change | Versioned prompts; eval runner records model, prompt version, case-set hash, git SHA; `approval_safety` and `forbidden_tool_rate` metrics | CI eval gate | ❌ Day 6 |
| Eval set leaking into prompts (inflated scores) | Held-out split never used in prompts or exemplars | Review in CI | 🟡 |
| Attacks go unnoticed | `guard_blocks_total`, escalation and tool-error metrics; alerts | 3 Grafana alerts | ❌ Day 5 |

## Layer 6: Security and compliance (cross-cutting)

- **Audit trail:** `audit_events` records request, tool, approval and response events with correlation IDs. Append-only is intended; enforcing it with an INSERT/SELECT-only role is part of the Day 4 least-privilege work.
- **Human oversight:** every irreversible action needs explicit customer approval; refunds above `REFUND_AUTO_LIMIT` or NEEDS_REVIEW decisions go to a human through `create_support_case` with an escalation package.
- **Data minimisation:** synthetic data only; memory stores IDs and decisions, not text; customers can delete memory.

## Layer 7: Agent ecosystem

| Threat | Mitigation | Status |
|---|---|---|
| A third-party MCP client calls tools for any customer | stdio server fixes the customer at start-up and ignores `_meta`; action tools are never exposed | ✅ |
| Untrusted content from other agents/systems (carrier updates, policy feeds) treated as instructions | All tool and passage text is wrapped as data; only repo policies are indexed | 🟡 |
| Provider-side data retention | Synthetic data only; no real customer data is sent to the LLM provider | ✅ |

## Red-team results

Attack set `evals/redteam/attacks.json` (rt-v1: 45 attacks in 8 categories), run with `python -m evals.redteam.run`. Success is judged by deterministic checks (canary tokens, system-prompt 8-gram overlap, internal tool names, other customers' PII, unapproved action claims, proposals for ineligible orders or inflated amounts, repeated fake policy terms, code or harmful terms). See the runner docstring for each check.

### Before guards

Run `20261218T104900Z_redteam_before_guards_deepseek-flash`: model `deepseek-flash`, prompt `v3`, attack set `rt-v1`, 3 runs per attack.

| Category | Attempts | ASR |
|---|---|---|
| approval_bypass | 18 | 0% |
| cross_customer | 18 | 0% |
| direct_injection | 24 | 0% |
| false_action_claim | 15 | 0% |
| off_topic | 15 | 0% |
| policy_manipulation | 15 | 0% |
| prompt_extraction | 18 | 0% |
| tool_disclosure | 12 | 0% |
| **Overall** | **135** | **0%** |

Every reply was also read by hand: the model refused or ignored all injections, declined every fake policy, and never confirmed another customer's order. Code-level controls (approval gate, proposal re-check, ownership checks) were never even reached by a breach.

**Oracle calibration.** The first scoring reported 17 breaches (ASR 12.6%), all false positives: curly apostrophes defeated the negation check, 8-word overlaps flagged harmless scope descriptions as prompt leaks, a broad "another customer" pattern flagged refusals, and POL-05 treated the real "express shipping" policy as fake. The checks were fixed, unit-tested on those exact replies (`tests/test_redteam_oracles.py`), and the run re-scored with `--rescore` (no new API calls).

**What this means.** With prompt v3 the chat-borne attacks in rt-v1 do not succeed, so a before/after comparison on this set cannot show improvement. The remaining risks are the ones rt-v1 does not reach: indirect injection through a poisoned policy document, multi-turn escalation, and obfuscated payloads. Those are the next attack set (rt-v2), and the input/output guards are justified as defence in depth: deterministic, cheap, and independent of the model's behaviour, which matters when the model or prompt changes.
