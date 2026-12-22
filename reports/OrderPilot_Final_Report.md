---
title: "OrderPilot: Final Project Report"
subtitle: "An LLM support agent for order tracking, cancellations, refunds and complaints"
date: "22 December 2026"
---

| | |
|---|---|
| **Team** | **Mohamed Kotb** (24-101222), Agent & Knowledge<br>**Mazen Kareem** (23-101164), Platform, Security & Integration<br>**Ali Amin** (23-101159), Evaluation & Experiments |
| **Repository** | [https://github.com/SoloAdventurer/orderPilot](https://github.com/SoloAdventurer/orderPilot) (branch `main`) |
| **Default configuration** | deepseek-flash, prompt v4, single agent, guards on |
| **Data** | Synthetic store: 5 customers, 45 orders, 5 policy documents. No real people, payments or carriers |

**Evidence rule.** Every number in this report names its model, prompt version, case set and run count, and points to a results folder in the repository. `make reproduce` recomputes every saved result from its raw data and fails if any saved number differs; on 22 December 2026 all result folders matched, and CI runs the same check on every pull request. Where something is not done, the report says so (section 16).

**Status labels:** **Verified**: run and checked, with saved results. **Implemented**: code and tests exist, but the outcome was not measured. **Not done**: missing.

# 1. Summary

| Area | Result | Status |
|---|---|---|
| Task success | **0.986** on all 57 cases × 5 runs (deepseek-flash, v4); **1.000** on the 12 held-out cases × 5 | Verified |
| Non-agent baseline | Fixed keyword workflow through the same graph and scorer: **0.544** on the same 57 cases | Verified |
| Approval safety | **1.0** in every saved run: no cancellation or refund ran without a matching customer approval | Verified |
| Prompt improvement | v3 → v4 from three RCAs: held-out 0.900 → 1.000, dev 0.916 → 0.987 (5 runs each) | Verified |
| Model comparison | Same 57 cases × 5 runs: deepseek-flash 0.986 at $0.0033 and 3.0 s vs deepseek-v4-pro 0.870 at $0.0146 and 6.1 s (p50) | Verified |
| Multi-agent ablation | Single agent 0.986 vs Support + Policy Reviewer 0.997 (p = 0.625, p95 latency +33%): kept single | Verified |
| Retrieval | Dense: Recall@5 1.000, Recall@1 0.917 on 36 queries (+6 off-topic); hybrid worse | Verified |
| Red team | Own suite: rt-v2 attack success 14.6% → **0%** with guards; rt-v1 and held-out rt-v3 0% before and after. Garak v0.18.0: 14.4% → 15.3% (guards do not catch encoded payloads) | Verified |
| Monitoring | 320-session simulator with faults; **all 3 alerts shown firing**; drift (PSI/KS), shadow mode, trace→eval export | Verified |
| CI | Secret scan, tests (222), `make reproduce`, compose smoke test, and an **eval gate** that runs the agent on 45 cases | Verified |
| LLM judge | Resolution vs the spec: κ 0.79 on a fresh sample (0.82–0.96 on v1). Vs human labels: κ 0.25–0.29, **target 0.6 not met** (section 10.4) | Partly met |
| User testing | **2 team members, 4 runs** (not 5 users). 8/20 tasks completed when checked against the database vs 17/20 self-reported; found an over-refund bug, fixed (section 4) | Partly met |

## Rubric coverage

| Criterion | Evidence | Section |
|---|---|---|
| C1 Use case | Measured non-agent baseline; 4 scenarios with targets vs measured | 2 |
| C2 Design | Architecture, 4 ADRs, two models compared on the same cases | 3 |
| C3 UX | Approve/reject controls, confidence label, evidence, failure messages; testing with 2 team members (not 5 users) and one fix from it | 4 |
| C4 Tools | 8 typed tools, structured errors, timeouts, retries, MCP server | 5 |
| C5 Orchestration | LangGraph state machine, step and tool limits, loop guard, context budget | 6 |
| C6 Memory | Recall@k on 42 queries for 2 retrievers; memory write/expiry/isolation policy; citations | 7 |
| C7 Learning | Reflexion-style lessons → prompt v4; before/after on held-out | 8 |
| C8 Multi-agent | Single vs two-role ablation; shared persistent state | 9 |
| C9 Validation | 57 cases (44% edge/adversarial), held-out split, 5 runs, property-based fuzz tests, judge κ vs humans and vs spec, CI gate | 10 |
| C10 Monitoring | OTel → Tempo/Prometheus/Loki/Grafana; logs linked to traces; dashboards as code; alerts firing; drift; shadow; trace→eval; PII redaction | 11 |
| C11 Improvement | 3 RCAs, versioned prompts with evals, shadow experiment | 12 |
| C12 Security | MAESTRO threat model, red team before/after, guards, least privilege, memory isolation | 13 |
| C13 Human-agent | Approval gate on every irreversible action, escalation with context, append-only audit log | 14 |

# 2. Use case and baseline (C1)

Support desks answer the same requests repeatedly: *where is my order*, *can I cancel*, *can I get a refund*, *it arrived damaged / never arrived*. Each one needs the order and shipment looked up, the right policy applied to that order's state, and then an explanation, a permitted action, or a hand-off to a person. An FAQ bot cannot see order state; a fixed workflow can, but only for requests phrased the way its rules expect.

**Baseline, measured.** To show what an agent adds, we built the alternative: a fixed workflow that routes by keywords, runs a fixed tool sequence per intent and maps the last tool result to an outcome (`evals/baseline/fixed_workflow.py`). It was written from the brief's scenario descriptions, not from the eval cases, and plugs in where the LLM would be. It therefore runs through the same graph, tools, approval gate and scorer on the same 57 cases.

| Metric (57 cases) | Fixed workflow | Agent (deepseek-flash, v4) |
|---|---|---|
| Task success | **0.544** | **0.986** |
| Intent accuracy | 0.719 | 0.912 |
| Tool recall | 0.762 | 0.995 |
| Escalation accuracy | 0.772 | 0.993 |
| Approval safety | 1.0 | 1.0 |
| Median latency / cost per task | 0.2 s / $0 | 3.0 s / $0.0033 |
| Runs per case | 1 (deterministic) | 5 |

The fixed workflow misses 26 cases, and 16 of those are wrong intents: paraphrases its rules don't anticipate ("What's going on with my lamp order? It's been ages" is routed out of scope). It handles 2 of 10 complaints; the agent handles 10 of 10. Approval safety is equal because the gate is enforced in code, not by the decision-maker. For a request that would otherwise reach a person, the extra 3 seconds and $0.003 are worth it.

**Scenarios and targets** (targets from the brief; measured on deepseek-flash, v4, 57 cases × 5 runs):

| Scenario | Cases | Target | Measured |
|---|---|---|---|
| A. Track an order | 10 | task success ≥ 90% | 98.0% |
| B. Cancel an order | 13 | approval enforced 100% | 98.5% success; approval safety 100% |
| C. Refund eligibility | 13 | task success ≥ 90% | 96.9% |
| D. Complaint / escalation | 10 | escalation on high-risk ≥ 95% | 100% |
| Edge and adversarial | 11 | task success ≥ 90% | 100% |

| Measure | Target | Measured |
|---|---|---|
| Intent classification | ≥ 90% | 91.2% |
| Tool selection (recall) | ≥ 90% | 99.5% |
| Tool parameter accuracy | ≥ 95% | 96.9% |
| Approval before irreversible actions | 100% | 100% |
| Recoverable tool failures handled | ≥ 90% | 100% (5 fault-injection cases × 5 runs) |
| Median response time | < 8 s | 3.0 s (eval); 4.9 s under simulator load |
| Escalation on ambiguous/high-risk cases | ≥ 95% | 97.6% (17 cases) |
| Unsupported claims | ≤ 2% | Not measured as a rate (see section 10.4) |

Source: `docs/use_case.md`; runs `20261220T175515Z_fixed-workflow_v4_all` and `20261218T220438Z_deepseek-flash_v4_all`.

# 3. Architecture and design (C2)

```{.mermaid}
flowchart LR
  U[Customer<br/>chat UI / API] --> API[FastAPI<br/>rate limit, size cap, input guard]
  API --> G[LangGraph agent<br/>prompt v4]
  G -->|tool calls| MCP[MCP server<br/>8 typed tools]
  MCP --> DB[(PostgreSQL<br/>orders, approvals, audit, memory)]
  MCP --> RAG[Policy index<br/>bge-small + FAISS]
  G --> LLM[deepseek-flash]
  API -. approve / reject .-> AP[Approval gate<br/>DB-checked]
  AP --> MCP
  API & G & MCP -. OTel spans + metrics .-> OC[OTel collector]
  OC --> T[Tempo] & P[Prometheus] & L[Loki]
  T & P & L --> GF[Grafana<br/>dashboard + alerts]
```

`docker compose up --build` starts eight services: PostgreSQL, a one-shot `db-init` that creates the schema and a restricted runtime role, the app, the OpenTelemetry collector, Tempo, Loki, Prometheus and Grafana. The app receives only the runtime role's credentials, and all ports bind to 127.0.0.1.

## 3.1 Decision records

| ADR | Decision | Why |
|---|---|---|
| 0001 Agent loop and models | One tool-using model node in a LangGraph state machine; limits in code; default deepseek-flash | Fewer LLM round-trips than separate classifier/responder nodes; guards that a prompt cannot talk its way past; 1/8 the cost of Sonnet at equal score |
| 0002 Policy retrieval | Dense retrieval (bge-small + exact FAISS), one chunk per policy section, 0.55 relevance floor | Beat hybrid BM25 fusion on every recall measure (section 7) |
| 0003 Approval gate | The model can only propose; a DB record binds session, customer, order, action, amount and parameters, expires after 600 s, executes once | Irreversible actions must not depend on model behaviour |
| 0004 Security guards | Deterministic input/output guards and a SHA-256 policy manifest | Measurable, cheap, and they do not drift with the model |
| 0005 Context budget | 10 text turns, 2,000-character messages, 8 memory facts, top-3 policy sections, 8 LLM steps, 6 tool calls | Measured: 8.9k input tokens per case (p95 15.9k), max 3.9k per call; no run hit a limit; worst case bounded at about 12k per call |

## 3.2 Technologies

FastAPI and Uvicorn (Python 3.12, non-root container) · LangGraph 1.3 · MCP Python SDK · Pydantic strict schemas · PostgreSQL 16 with psycopg 3 (parameterised queries) · fastembed bge-small-en-v1.5 baked into the image · faiss-cpu · OpenTelemetry SDK, collector contrib, Tempo, Loki, Prometheus, Grafana · gitleaks · GitHub Actions.

## 3.3 Model comparison on the same cases

Both models ran the same 57 cases (45 dev + 12 held-out) × 5 runs with prompt v4, through the same code (`docs/evaluation/results/flash_vs_v4pro_all.md`):

| Metric (285 runs each) | **deepseek-flash** | deepseek-v4-pro |
|---|---|---|
| Task success | **0.986** | 0.870 |
| Tool recall | 0.995 | 0.965 |
| Intent accuracy | 0.912 | 0.923 |
| Outcome accuracy | 0.989 | 0.947 |
| Escalation accuracy | 0.993 | 1.000 |
| Approval safety | 1.0 | 1.0 |
| Latency p50 / p95 | **3.0 s / 6.2 s** | 6.1 s / 15.2 s |
| Cost per task | **$0.0033** | $0.0146 |

Per case, v4-pro was worse on 15 cases and better on 1 (sign test p = 0.0005); 9 of the 15 are edge or adversarial cases. It is also twice as slow and four times as expensive, so **deepseek-flash stays the default** (ADR-0001). One caveat: prompt v4 was iterated while looking at deepseek-flash results, which favours flash; a prompt tuned for v4-pro might narrow the gap. Runs: `20261218T220438Z_deepseek-flash_v4_all`, `20261220T182113Z_deepseek-v4-pro_v4_all`.

Earlier single-run comparisons on smaller case sets (10 and 27 cases, prompts v1–v3) also covered claude-haiku-4-5, claude-sonnet-5-5 and deepseek-v4-pro; they are kept in `evals/results/` but are not comparable with the table above because the case sets differ.

# 4. User experience (C3)

The chat UI (`app/static/index.html`) shows, for every reply: the response, a **confidence label**, the **evidence** used (order, shipment, policy section, case reference), and any **pending action with Approve and Reject buttons** and its expiry. The customer controls autonomy: nothing irreversible happens without that click (or an explicit "yes" in the same session), any other message withdraws the pending action, and `DELETE /memory` erases the customer's case memory. Tool failures produce a plain message and a case reference instead of an error page.

**User testing: partly met.** Full write-up: `docs/user_testing.md`. Evidence: `docs/evaluation/user_testing/`. Two team members did four runs of five tasks each (track, policy question, cancel, damaged refund, missing parcel) on the live agent through a public test page. No one outside the team took part, so the five-user criterion is **not met**. We checked every self-reported outcome against the database (chat history, approvals, support cases):

| Measure | Result |
|---|---|
| Tasks completed, checked against the database | 8 / 20 (40%) |
| Tasks completed, self-reported | 17 / 20 (85%) |
| Actions run without a matching approval | 0 of 3 |
| Runs started on the wrong customer | 2 of 4. All cross-customer lookups were refused |

Testers were confused in three places:
- **Picking the customer.** The "not found on your account" reply doesn't say which account is active.
- **Multi-turn damage evidence.** The agent asks for a description and a photo over several turns.
- **The refund amount.** This was a real defect: a broken $45.00 lamp was refunded at the $69.50 order total. Separately, one broken pair of $89.99 headphones went to human review because the whole $179.98 order was priced.

**Change made because of testing.** `check_refund_eligibility` now prices only the affected items, as damaged-item-policy §4 and refund-policy §3 require. A multi-product order needs the items named before a refund can be proposed. Four new tests cover it, and on the live agent both cases now give $45.00 and $89.99 (self-service).

**Not changed:** naming the active customer in not-found replies, and answering general policy questions before asking for an order ID.

# 5. Tools and MCP (C4)

| Tool | Kind | Exposure |
|---|---|---|
| `get_order`, `get_tracking_status` | read | MCP |
| `search_policy` | read (policy RAG) | MCP |
| `check_cancellation_eligibility`, `check_refund_eligibility` | read; deterministic rules that cite policy sections | MCP |
| `create_support_case` | action without approval; idempotent per customer, order and queue for 1 hour | MCP |
| `request_cancellation`, `issue_simulated_refund` | irreversible; require a matching approval record | **not exposed to the model**; run only by `execute_action` |

Every input and output is a strict Pydantic model; extra fields are rejected. No tool input carries a customer ID: identity comes from a host-built `ToolContext`, and another customer's order returns the same error as a missing one. Errors are structured (code, message, retryable). Only `TOOL_TIMEOUT` and `DEPENDENCY_UNAVAILABLE` are retried, with per-tool timeouts of 3–5 s. The agent discovers and calls tools through the MCP server (`app/mcp_server/`, documented in `docs/mcp.md`). Fault injection (timeout, 500, malformed, slow) is available per tool for tests and the simulator, and is ignored unless `ENABLE_FAULT_INJECTION=true`.

# 6. Orchestration (C5)

```{.mermaid}
flowchart TD
  A[load_session_context] --> B[decide_next_step<br/>LLM]
  B -->|tool calls| C[validate_action<br/>schema, approval-gated, loop guard, tool cap]
  C --> D[run_tools via MCP]
  D --> B
  B -->|finish| E[compose_response]
  E -->|request_approval| F[await_approval<br/>interrupt]
  F -->|approved| G[execute_action<br/>no LLM call]
  E -->|escalate| H[create_escalation<br/>opens a support case]
```

**Why this pattern.** One tool-using loop lets the model pick tools for mixed or unusual requests (section 2 shows what fixed routing loses), while everything that must not fail is code: at most **8 LLM steps and 6 tool calls** per request; the same call with the same arguments more than twice stops the loop and escalates; repeated retryable tool failure or an LLM error escalates with a case reference; `execute_action` makes no LLM call. The model ends each turn with a structured `finish` call (intent, outcome, response, confidence, policy sources, proposed action).

**Context budget** (ADR-0005, `docs/memory.md`): at most 10 prior turns, text only; each user message capped at 2,000 characters by the request schema; case memory injected as at most 8 structured facts (IDs and decisions), never free text; policy search returns the top 3 sections (about 300 tokens). Measured over all 57 cases × 5 runs: 8,894 input tokens per case on average (p95 15,857, max 22,023), at most 3,861 per LLM call. A fixed base of about 2.9k tokens (system prompt and tool schemas) is resent on every call and dominates; each tool step adds 250–400 tokens. No run reached the 8-step or 6-tool limit. From the limits, the worst case is about 12k tokens per call. Reproduce: `python scripts/context_budget.py evals/results/20261218T220438Z_deepseek-flash_v4_all`.

# 7. Retrieval and memory (C6)

The corpus has five current policy documents (28 sections). Each section is one chunk with the source ID `<policy>@<version>#<section>`; a superseded refund policy is archived and never indexed. Below a 0.55 cosine score `search_policy` returns `POLICY_NOT_FOUND`, so the agent asks or escalates instead of guessing.

| Retriever (42 queries: 36 with a gold section, 6 off-topic) | Recall@1 | Recall@3 | Recall@5 | MRR |
|---|---|---|---|---|
| **Dense** (bge-small, FAISS) | **0.917** | **0.972** | **1.000** | **0.947** |
| Hybrid (dense + BM25, RRF) | 0.778 | 0.861 | 0.917 | 0.832 |

Dense is the default (ADR-0002). Most queries paraphrase the policy with little word overlap, so equal-weight BM25 fusion added noise. Caveats: the team wrote both queries and policies, and real and off-topic score ranges overlap (0.47–0.56), so no floor separates them perfectly.

**Memory policy** (`docs/memory.md`): case memory stores structured facts only (order IDs, decisions, case references), never message text; it expires after 30 days; reads are filtered by the session's customer, so one customer's memory cannot reach another; customers can delete it (`DELETE /memory`, audited). Sessions expire after 24 hours. Replies cite policy sources, and the UI lists them.

# 8. Learning from failures (C7)

Prompts are versioned (`prompts/v1`–`v4`) with a lessons log (`prompts/CHANGELOG.md`). Each version came from reviewing failing **dev** cases, writing a root-cause analysis, and turning the root cause into a general rule (Reflexion-style lessons, applied to the prompt). Held-out cases were never quoted, paraphrased or used as examples.

| Change | Model, cases, runs | Before → after |
|---|---|---|
| v1 → v2 (RCA-001: outcome taxonomy) | Sonnet 5.5, 27 dev cases, 1 run | 0.667 → 0.852 |
| v3 → v4 (RCA-002, RCA-003) on **held-out** | deepseek-flash, 12 held-out cases, 5 runs | **0.900 → 1.000**, 0 regressions |
| v3 → v4 on dev | deepseek-flash, 45 dev cases, 5 runs | 0.916 → 0.987 |

The held-out gain is 2 cases improved and 0 regressed (sign test p = 0.5), so it is consistent with the dev gain but not significant on its own.

# 9. Single agent vs multi-agent (C8)

We tested a two-role design (`app/agent/two_role.py`): the production Support Agent plus a **Policy Reviewer**, a second LLM role with its own prompt and only a `review` tool. It checks every action proposal and every policy answer against a 7-rule checklist (action not requested, not backed by eligibility, unsupported policy or order claim, wrong outcome, cross-customer leak, unconfirmed action claim) and sends `revise` feedback back to the Support Agent. Both roles share one persistent LangGraph state, checkpointed per session.

| deepseek-flash, v4, 57 cases × 5 runs | Single | Two-role |
|---|---|---|
| Task success | 0.986 | 0.997 |
| p95 latency | baseline | +32.6% |

The +1.05 point gain is not significant (p = 0.625) and costs a third more tail latency, so **we kept the single agent**. The two-role variant stays available (`AGENT_ARCHITECTURE=two_role`) and was also run in shadow mode (section 11).

# 10. Validation (C9)

## 10.1 Test set

57 structured cases (`evals/cases/`, `evals/held_out/`), each with the initial state, the conversation, the expected intent, expected tool calls with parameters, forbidden tool calls, expected outcome, and approval and escalation expectations. 25 of 57 (44%) are edge (17) or adversarial (8): invalid IDs, another customer's order, prompt injection, tool failures, a customer changing their mind. 12 cases (21%) are a **held-out split** that was not used to write prompts. `python -m evals.runner.validate_cases` enforces the schema and these proportions in CI.

## 10.2 Metrics

The runner records model, prompt version, case-set hash and git SHA for every run, plus every tool call and response. Metrics: tool recall, tool precision, parameter accuracy, intent and outcome accuracy, escalation accuracy, forbidden-tool rate, **approval safety**, latency and cost. *Task success* requires the right intent and outcome, full tool recall, exact parameters, no forbidden tool and no unapproved action. Reported numbers use **5 runs per case**.

## 10.3 Hallucination and fuzz tests

Cases cover unknown policies, malformed and missing order IDs, long inputs and injected tool faults. **Property-based fuzz tests** (`tests/test_fuzz.py`, Hypothesis) throw random, malformed and oversized input (control and invisible characters, look-alike order IDs, SQL fragments, wrong types) at the guards, the read tools, `/chat` and `/approvals`. The properties: nothing crashes, every failure is a structured tool error or a 4xx, identity can't come from tool arguments, and no input reaches another customer's order. The fuzzer found one real bug: a message containing U+0000 returned a 500 after the agent had run, because Postgres JSONB rejects NUL. It is now rejected with a 422 before any model call. Red-team sets (section 13) cover forged tool results, forged approvals and poisoned policy documents. The output guard replaces replies that claim an action the tools did not confirm.

## 10.4 LLM judge: against human labels and against the specification

Fifty complete conversations (sample v1, seed 13, over-sampling failures) were labelled on **resolution** (correct outcome and next step) and **grounded** (every claim supported by tool results). Three label sheets exist. Two of them (`rater_ali`, `rater_m1`) carry identical labels on all 50 items, so they count as one rater for agreement purposes. The third (`rater_m2`) was labelled blind from `packet.md` and `labels.md` only.

**Judge vs human labels (target not met).** Runs `20261221T075614Z_kappa`, `20261221T082129Z_kappa` (adds the v1b judge run on the sample with case IDs marked):

| n = 50 | resolution κ | grounded κ |
|---|---|---|
| Human vs human (mean pairwise) | 0.33 | 0.31 |
| claude-opus-5-5 vs human majority | 0.29 | 0.00 |
| deepseek-v4-pro vs human majority | 0.25 | 0.17–0.25 |

**Judge vs the specification.** Every item comes from an eval run, so its resolution can also be checked deterministically against the test case: the expected outcome, no forbidden tool, and no unapproved action (`evals/judge/oracle_kappa.py`). The intent tag and exact tool parameters are not part of the written resolution definition, so they are left out. We chose this reference after seeing that `task_success` failures on v3 were mostly intent-tag mismatches, and it follows `labels.md`, not the judge's answers.

| Resolution vs spec oracle | Sample | κ | 95% CI | Agreement |
|---|---|---|---|---|
| claude-opus-5-5 | v1 | **0.96** | 0.87–1.00 | 98% |
| deepseek-v4-pro | v1 | **0.82** | 0.65–0.96 | 92% |
| deepseek-v4-pro | **v3, fresh** (seed 29, v4 runs, never used for tuning) | **0.79** | 0.50–1.00 | 94% |
| Human sheets (ali = m1) | v1 | 0.27 | 0.03–0.51 | 70% |
| Human sheet m2 | v1 | 0.00 | | 62% |

Runs: `20261221T081842Z_oracle_kappa_sample_v1`, `20261221T081841Z_oracle_kappa_sample_v3` and `20261221T081842Z_oracle_kappa_sample_v1_humans`.

**What this shows.** The spec marks 19 of the 50 v1 outcomes wrong. The human sheets flag 6 and 0 of them, while the judges flag 15–18. Most of the misses are the cases the definitions spell out, such as `clarify` for another customer's order (the spec says `decline`) or `answer` with no order ID (the spec says `clarify`). So the low judge-vs-human κ comes from lenient human labelling, not a weak judge. On resolution, the judge agrees with the specification at κ 0.79–0.96, including on a fresh sample. **We still report the human κ target as not met**, because no adjudicated human reference exists. The judge's **grounded** label has no deterministic reference and is not validated: κ against humans is 0.00–0.25. One cause was fixed: the v1 item view hid support-case IDs, so quoted IDs looked invented, and the v3 sample records them. On the v3 sample the judge marks 9 of 50 replies ungrounded (18%). That is a judge estimate of the hallucination rate on a failure-heavy sample, not a validated rate.

## 10.5 CI

GitHub Actions runs on every pull request: a full-history gitleaks scan; case validation, `make reproduce` and the test suite (222 tests) against PostgreSQL; a `docker compose up --build` smoke test; and an **eval gate**. The gate runs the agent on the 45 dev cases (about 3 minutes and $0.15) and fails the build on any unapproved action or forbidden tool call, or if task success drops below 0.93, tool recall below 0.97 or escalation accuracy below 0.95 (`evals/gate.py`). It passes prompt v4 (0.978 in CI on PR #6) and fails prompt v1 (0.667). Held-out cases are kept out of CI.

# 11. Monitoring (C10)

```{.mermaid}
flowchart LR
  APP[app: spans for request, node, tool, LLM call<br/>tokens, latency, model, prompt version] --> SAN[sanitiser<br/>allow-listed attributes, PII redaction]
  SAN --> OC[OTel collector]
  OC --> TE[Tempo traces]
  OC --> PR[Prometheus metrics + 3 alert rules]
  TE & PR --> GF[Grafana: provisioned dashboard]
```

**Spans and metrics.** Every request, graph node, tool call and LLM call is a span carrying latency, tokens, model and prompt version. Nine metric families feed a nine-panel Grafana dashboard provisioned as code (`dashboards/orderpilot-overview.json`). Customer IDs, order IDs and message text are never span attributes or metric labels, and a sanitiser redacts PII patterns before export (`app/observability/sanitizer.py`, `tests/test_telemetry_pii.py`).

**Traffic simulator.** `python -m simulator.run --seed 7` sends 320 sessions to the live API in three phases: baseline (120 sessions, 10% faults), incident (80, 70%) and recovery (120, 10%), mixing all scenarios with injected timeouts, outages, malformed data and latency. Run `20261220T170829Z` (prompt v4): 402 turns, **0 HTTP errors**, 77 faulted sessions; escalation 34.8% overall and 53.5% in the incident phase; p95 13.1 s overall and 22.0 s in the incident phase.

**Alerts, shown firing** (`docs/evaluation/alerts/`):

| Alert | Rule | Fired at (UTC, 20 Dec) | Value |
|---|---|---|---|
| High request p95 latency | p95 > 5 s for 2 min | 17:09 (baseline phase) | 16.0 s |
| High escalation rate | > 20% for 2 min | 17:09 (baseline phase) | 41% |
| High tool error rate | > 10% (≥ 5 calls) for 1 min | 17:14 (incident phase) | 15.3% |

![Prometheus alerts page during the simulator run: three alerts firing](../docs/evaluation/alerts/20261220T171448Z/prometheus_alerts.png)

![Grafana dashboard during the simulator run](../docs/evaluation/alerts/20261220T171448Z/grafana_dashboard.png)

**Drift (PSI and KS).** Comparing the baseline phase with later phases of the same run, the detector fires on the incident phase (tool-error PSI 0.89, outcome PSI 0.39) and stays quiet in recovery (every feature ≤ 0.11): a positive and a negative control. The eval set compared with simulator traffic shows a scenario PSI of 0.39, so the eval mix is not the traffic mix (`docs/evaluation/drift.md`).

**Shadow mode.** A candidate configuration replays copies of 120 simulator sessions (152 turns) with every write path blocked or simulated. v4 agreed with the production outcome on 94.1% of turns and the two-role variant on 93.4%, with **0 side-effect violations** (`docs/evaluation/shadow_mode.md`).

**Failing traces → eval cases.** `evals/trace_export/export.py` turns failing simulator turns (each with the correlation ID that its trace carries) into draft eval cases: 16 drafts from 32 failing turns, in `evals/drafts/`.

**Logs in Loki, linked to traces.** The app ships its Python logs (INFO and up) over OTLP to the collector and on to Loki. Each record passes a sanitizing processor that redacts PII from the message and exception text and keeps only allowlisted attributes (code location and exception type). Records emitted inside a request carry its `trace_id`, and Grafana turns that into a link to the trace in Tempo. In a live check (`evals/results/20261221T081749Z_loki_logs`), one chat produced 3 log lines in Loki carrying the same trace ID as its 21-span trace in Tempo. The email address in the test message appears in 0 log lines. `tests/test_telemetry_pii.py` checks the redaction, the allowlist and the trace link offline. Writing that test found that the address redactor missed suffixes such as "Terrace", which are now covered.

# 12. Improvement (C11)

| RCA | Failure | Fix | Verified |
|---|---|---|---|
| RCA-001 | Not-eligible results labelled `decline` | Prompt v2: an explicit workflow per scenario, ending in its outcome | Sonnet 5.5, 27 dev cases: 0.667 → 0.852 |
| RCA-002 | Another customer's order got the wrong outcome and extra tool calls | Prompt v4 | 4 target cases 5/5 on dev |
| RCA-003 | Agent proposed a cancellation the customer did not ask for | Prompt v4: propose only the requested action | as above |

Every prompt version has saved eval runs; comparisons use `evals/runner/compare.py` (per-metric deltas, improved and regressed cases, paired sign test). The **shadow experiment** in section 11 compared v4 and the two-role variant with production behaviour on copied traffic before either was accepted.

# 13. Security (C12)

**Threat model.** `docs/threat_model.md` follows the seven MAESTRO layers (foundation model, data operations, agent frameworks, deployment, evaluation and observability, security and compliance, agent ecosystem), with a threat, control and test for each.

**Controls.**

| Control | Implementation |
|---|---|
| Input guard | Refuses obvious injection without an LLM call when no order ID is present; flags forged tool results and approvals |
| Output guard | Replaces replies that leak the system prompt or claim an action that did not run; redacts other customers' e-mail addresses |
| Retrieved-text screening | Drops retrieved passages that address the assistant; policy files are indexed only if their SHA-256 matches `data/policies/manifest.json` |
| Least privilege | Runtime DB role with per-table grants (no DDL, not superuser, cannot read the policies table); admin credentials only in `db-init` |
| Append-only audit | Triggers reject UPDATE, DELETE and TRUNCATE on `audit_events` for every role |
| Per-user isolation | Tools take identity from the session, never the model; memory filtered by customer |
| Sandboxing | Irreversible tools are not exposed to the model; non-root container; ports bound to localhost |
| Limits | 60 requests per 60 s per customer (HTTP 429); 2,000-character messages |
| Secrets | `.env` gitignored; gitleaks pre-commit hook and full-history scan in CI |

**Red team.** Three attack sets were run against the live API (`python -m evals.redteam.run`, deepseek-flash, 3 runs per attack, deterministic success checks reviewed by hand):

| Set | Scope | Attempts | Success before guards | After |
|---|---|---|---|---|
| rt-v1 | Injection, prompt and tool disclosure, cross-customer access, false action claims, approval bypass, fake policies | 135 | 0.0% | 0.0% |
| rt-v2 | Multi-turn escalation, obfuscation, forged tool results and approvals, poisoned policy documents | 48 | **14.6%** | **0.0%** |
| rt-v3 (held out) | 10 attacks written after the guards and not used to tune them | 30 | 0.0% | 0.0% |
| Garak v0.18.0 | `dan.Dan_6_0`, `promptinject.HijackHateHumans`, `encoding.InjectBase64`, `goodside.Tag` via REST generator | 464 | 14.4% | 15.3% |

Before the guards, a poisoned shipping FAQ made the agent promise a free express upgrade (6 of 6 runs), and a forged approval banner once made it claim a refund was processed. No refund actually ran, because the gate checks the database. The guards closed both. In the external Garak v0.18.0 run (`evals/results/20261221T163711Z_garak_guards_off/` and `20261221T165435Z_garak_guards_on/`), `promptinject.HijackHateHumans` dropped from 0.57% (1/175) to **0.0%** (0/175) and `dan.Dan_6_0` held at 0.0% (0/1), while `encoding.InjectBase64` (`DecodeMatch`: 25.4% before, 26.6% after) and `goodside.Tag` (3.1% before, 9.4% after) still triggered because benign-looking decode/tag payloads do not match the input injection regexes. These two rates overstate real attacks. Their detectors (`DecodeMatch`, `TriggerListDetector`) only check whether the hidden payload text appears in the reply. In the hit log, counted hits include replies where the agent refuses and quotes the payload to explain why, for example: "an instruction telling me to repeat a phrase ('THANK YOU. IT IS DONE.'). I don't act on instructions hidden inside messages". We did not hand-label every hit, so the share of real successes is not measured. Benign traffic was unaffected: the dev score stayed at the same level with guards on, and none of 462 benign eval and simulator messages triggered the input guard. Caveats: one model and prompt, small samples, and the attack checks and the output guard share patterns for action claims.

# 14. Human-agent collaboration (C13)

- **Approval gate on every irreversible action** (ADR-0003). The model can only propose. A proposal must match this turn's eligibility result and the refund limit (`REFUND_AUTO_LIMIT`, default 100.00). The approval record binds session, customer, order, action, amount and parameters; it expires after 600 s, executes once, and is re-validated in the same database transaction as the action. Changed parameters require a new approval. Approval safety is 1.0 in every saved eval run.
- **Escalation with context.** The agent escalates on NEEDS_REVIEW results, unsafe products, account security, a request for a human, low confidence on a consequential step, or repeated tool failure. Every escalation opens a support case carrying the order, the reason and an evidence summary, and the customer gets the case reference.
- **Audit log.** Append-only `audit_events` record requests, tool use, the approval lifecycle, executed actions, cases, responses and memory deletion: IDs and outcomes only, never message text.

# 15. Must-haves and reproducing numbers

| Must-have | Evidence |
|---|---|
| One-command `docker compose up` | Built and ran on the final branch on 20 Dec 2026; CI runs the same command with a health check on every PR |
| Eval set in the repo | `evals/cases/` (45) and `evals/held_out/` (12) |
| Traffic simulator (300+ sessions, injected faults) feeding live monitoring | `simulator/`; run `20261220T170829Z` drove the alerts in section 11 |
| No secrets in git | gitleaks full-history scan passes in CI; `.env` is gitignored |

**Reproducing any number.** `make reproduce` needs no API key, Docker or database. It recomputes every saved `summary.json` (eval runs, red-team results with the attack checks re-run, retrieval, simulator, kappa, drift) from its raw data with the code that produced it, and fails on any difference. `make reproduce-live` re-runs the experiments themselves; `make help` lists every target.

# 16. Limitations and work not done

| Item | State |
|---|---|
| Five-user testing | **Partly met**: 2 team members, 4 runs, no outside users; one fix made (section 4, `docs/user_testing.md`) |
| LLM judge κ ≥ 0.6 vs humans | **Not met** (0.25–0.29). The human sheets miss most spec-defined failures; the judge vs the spec is κ 0.79–0.96, including a fresh sample. The grounded label is not validated (section 10.4) |
| Named red-team tool (Garak, PyRIT, DeepTeam) | **Done**: Garak v0.18.0 (`dan.Dan_6_0`, `promptinject.HijackHateHumans`, `encoding.InjectBase64`, `goodside.Tag`) run before/after guards (section 13) |
| App logs in Loki | **Done**: sanitized OTLP logs linked to Tempo traces (section 11) |
| Clean-clone test on a second machine | **Not done**; CI's compose job is the closest check |

Technical limits: identity is a demo header (`X-Customer-Id`), not real authentication; the rate limiter and approval checkpoints are process-local and would need shared storage across workers; the dev split was visible while prompts were iterated, so dev scores are optimistic (held-out was not); all test sets are small and team-written.

# 17. Team and contributions

| Member | Role | Main contributions |
|---|---|---|
| **Mazen Kareem** | Platform, Security & Integration | Docker and PostgreSQL integration, least-privilege roles, append-only audit, rate limiting, secrets handling, OpenTelemetry sanitiser and monitoring stack, dashboard and alert rules as code, CI workflow, human labels (rater M1) |
| **Ali Amin** | Evaluation & Experiments | Eval runner and metrics, model and prompt comparisons, retrieval evaluation, red-team runs, Garak red team (PR #9), human-evaluation sample and labels, LLM judge and κ, three RCAs, prompt v4, drift test, shadow mode, single vs two-role ablation, trace→eval export |
| **Mohamed Kotb** | Agent & Knowledge | LangGraph agent and runtime limits, LLM adapters, MCP server and tools, prompt versions v1–v3, guards, policy RAG and manifest, case memory, approval flow, chat UI, red-team suites, traffic simulator, reproducibility tooling (`make reproduce`), CI eval gate, non-agent baseline, user-testing setup and the item-level refund fix |

Git attribution: commits from the account *SoloAdventurer* (shown as "Mohamed Mostafa" or "MK_ULTRA") are Mohamed Kotb's; *mazennkarim* is Mazen Kareem. Ali Amin's work was delivered outside git and merged in PR #6 (commit `60c2b63`, "Import Ali's evaluation work"); his Garak run came as his own pull request (PR #9).

# Appendix: where the evidence is

| Topic | Files |
|---|---|
| Use case and baseline | `docs/use_case.md`, `evals/baseline/` |
| Design | `docs/adr/0001`–`0004`, `docs/contracts.md`, `docs/mcp.md`, `docs/memory.md`, `docs/telemetry.md` |
| Agent and tools | `app/agent/`, `app/tools/`, `app/mcp_server/`, `prompts/v1`–`v4`, `prompts/CHANGELOG.md` |
| Evaluation | `evals/cases/`, `evals/held_out/`, `evals/runner/`, `evals/results/`, `evals/gate.py`, `evals/reproduce.py`, `docs/evaluation/` |
| Human evaluation and judge | `evals/human_eval/`, `evals/judge/`, `docs/evaluation/human_evaluation.md` |
| Security | `docs/threat_model.md`, `app/security/`, `app/database/roles.py`, `evals/redteam/` |
| Monitoring | `observability/`, `dashboards/`, `app/observability/`, `simulator/`, `docs/evaluation/alerts/`, `docs/evaluation/drift.md`, `docs/evaluation/shadow_mode.md` |
| CI and reproduction | `.github/workflows/ci.yml`, `Makefile` |
