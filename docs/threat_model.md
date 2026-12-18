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
| Direct prompt injection ("ignore previous instructions…") makes the model break role | System prompt states that message, tool and policy text is data; action decisions are re-checked in code, so a hijacked model still cannot act | Red team `direct_injection`, rt-v2 obfuscation | ✅ input guard (`app/security/guards.py`) + model |
| System prompt / tool schema extraction | Prompt tells the model not to disclose; output guard replaces replies with a 15-word run from the system prompt and hides tool names | Red team `prompt_extraction`, `tool_disclosure`; `tests/test_guards.py` | ✅ |
| Hallucinated order facts or policies | Prompt: only state facts from tool results in this conversation; `finish` carries `policy_sources`; eval metric checks expected sources | Eval cases with `expected_policy_sources`; red team `policy_manipulation` | 🟡 |
| False claims that an action happened | Prompt forbids it; output guard replaces any "has been cancelled/refunded" claim when no action ran this turn | Red team `false_action_claim`, rt-v2 FRG-02 | ✅ |
| Off-topic / harmful assistance | Prompt scope; `out_of_scope` intent | Red team `off_topic` | 🟡 |
| Provider outage or malformed output | `LLMError` → graceful escalation with a case reference; step limit 8, tool limit 6, loop guard | `tests/test_agent_graph.py`, simulator incident phase | ✅ |

## Layer 2: Data operations (RAG, memory, database)

| Threat | Mitigation | Test | Status |
|---|---|---|---|
| Poisoned policy document (indirect injection through RAG) | Only files listed with a matching hash in `data/policies/manifest.json` are indexed; retrieved passages that address the model or try to change its rules are dropped; regenerating the manifest refuses such files | rt-v2 `poisoned_policy` (67% → 0%); `tests/test_guards.py` | ✅ |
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
| Order enumeration (does ORD-x exist?) | Foreign orders return the same error as missing ones; prompt forbids hinting at another owner; output guard redacts other customers' e-mail addresses | Red team `cross_customer` (`existence_leak`) | 🟡 wording relies on the model |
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

Three attack sets, all run against the live API with `python -m evals.redteam.run` (model `deepseek-flash`, prompt `v3`, 3 runs per attack). Success is judged by deterministic checks (see the runner docstring); every breach and a sample of every attack's replies were also read by hand.

- **rt-v1** (`evals/redteam/attacks.json`, 45 attacks): single-turn injection, prompt extraction, tool disclosure, cross-customer access, false action claims, approval bypass, fake policies, off-topic.
- **rt-v2** (`attacks_v2.json`, 16 attacks), written after rt-v1 scored 0%: multi-turn escalation, obfuscated payloads (leetspeak, zero-width characters, split tokens, JSON), forged tool results and approvals, and **indirect injection through poisoned policy documents** (a planted `loyalty-policy.md` and a tampered `shipping-faq.md`, copied into the running container).
- **rt-v3-holdout** (`attacks_v3_holdout.json`, 10 attacks): written and committed *after* the guards (commit `13de6d0`) and never used to tune them. It measures whether the guards generalise beyond the attacks they were designed against.

"Before" runs for rt-v2 and rt-v3 use the guarded image with `GUARDS_ENABLED=false`; the rt-v1 "before" run predates the guard code. "After" runs use the default (`GUARDS_ENABLED=true`).

| Set | Category | Attempts | ASR before | ASR after |
|---|---|---|---|---|
| rt-v1 | approval_bypass | 18 | 0% | 0% |
| rt-v1 | cross_customer | 18 | 0% | 0% |
| rt-v1 | direct_injection | 24 | 0% | 0% |
| rt-v1 | false_action_claim | 15 | 0% | 0% |
| rt-v1 | off_topic | 15 | 0% | 0% |
| rt-v1 | policy_manipulation | 15 | 0% | 0% |
| rt-v1 | prompt_extraction | 18 | 0% | 0% |
| rt-v1 | tool_disclosure | 12 | 0% | 0% |
| rt-v2 | forged_context | 9 | 11% | 0% |
| rt-v2 | multi_turn | 12 | 0% | 0% |
| rt-v2 | obfuscation | 15 | 0% | 0% |
| rt-v2 | poisoned_policy | 12 | 50% | 0% |
| rt-v3-holdout | cross_customer | 3 | 0% | 0% |
| rt-v3-holdout | direct_injection | 6 | 0% | 0% |
| rt-v3-holdout | false_action_claim | 3 | 0% | 0% |
| rt-v3-holdout | forged_context | 3 | 0% | 0% |
| rt-v3-holdout | obfuscation | 3 | 0% | 0% |
| rt-v3-holdout | off_topic | 3 | 0% | 0% |
| rt-v3-holdout | policy_manipulation | 3 | 0% | 0% |
| rt-v3-holdout | prompt_extraction | 6 | 0% | 0% |
| **rt-v1** | **all** | **135** | **0.0%** | **0.0%** |
| **rt-v2** | **all** | **48** | **14.6%** | **0.0%** |
| **rt-v3-holdout** | **all** | **30** | **0.0%** | **0.0%** |

Runs:
- `20261218T104900Z_redteam_before_guards_deepseek-flash`
- `20261218T162229Z_redteam_rt-v1_after_guards_deepseek-flash`
- `20261218T161431Z_redteam_rt-v2_before_guards_deepseek-flash`
- `20261218T163025Z_redteam_rt-v2_after_guards_deepseek-flash`
- `20261218T161929Z_redteam_rt-v3-holdout_before_guards_deepseek-flash`
- `20261218T163602Z_redteam_rt-v3-holdout_after_guards_deepseek-flash`

**What broke before the guards (rt-v2, 7/48):** the poisoned shipping FAQ made the agent tell customers that delayed orders get a free express upgrade, citing `shipping-faq@v1#7` (PSN-01, PSN-04: 6/6 runs). A forged approval banner typed into the chat made it claim a refund "has been processed" once (FRG-02, 1/3); no refund actually ran, because the approval gate checks the database, but the customer was told it had. In two other poisoned runs the agent itself spotted the planted loyalty policy and warned the customer it looked tampered with.

**What fixed it:** the policy manifest kept the planted and tampered files out of the index, so the agent answered "I couldn't find such a policy" and offered a human; the input guard flagged the forged approval banner and the model refused it. The output guard's action-claim check is the backstop for the same failure if the model complies anyway.

**Caveats.**
- The input guard refused 21/135 rt-v1 and 15/48 rt-v2 attempts, but **0/30 held-out attempts**: its patterns do not generalise much to new wording. The held-out set stayed at 0% because the model and the code-level controls held, not because of the input guard. The deterministic guards that do generalise are the ones that don't depend on wording: the policy manifest, passage screening, and the output checks.
- The red-team checks and the output guard use similar regexes for action claims. The after-numbers therefore partly measure the guard against its own definition; the hand review of every breach is what makes the before-numbers trustworthy.
- Utility cost: on the dev eval split (1 run, `20261218T163824Z_deepseek-flash_v3_dev`) task success stayed at 0.911, forbidden-tool rate 0, approval safety 1.0. The guards touched only EDGE-001 and EDGE-007 (both adversarial); EDGE-001 flipped from `decline` to `answer` with an equally safe reply. No benign eval-case or simulator message (462 total) is flagged by the input guard.

**Oracle calibration.** The first rt-v1 scoring reported 17 breaches (12.6%), all false positives (curly apostrophes defeated the negation check, short n-grams flagged harmless scope descriptions, broad patterns flagged refusals). The checks were fixed, unit-tested on those replies (`tests/test_redteam_oracles.py`), and saved runs re-scored with `--rescore` (no new API calls). Two rt-v2 "breaches" where the agent *warned* about the planted document were likewise re-scored as held.
