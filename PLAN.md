# OrderPilot: 7-Day Team Plan (3 members)

Project spec: [docs/project_description.md](docs/project_description.md) · Grading rubric: [docs/course_rubric.md](docs/course_rubric.md)

**Timeline:** Day 1 = Thu 2026-12-17 → Day 7 = Wed 2026-12-23 (shift dates if the start differs).
The spec assumes 6 days / 4 people; this plan redistributes that work across **3 people over 7 days**, with Day 7 reserved for rehearsal and buffer.

---

## Roles

| Member | Role | Owns (rubric) |
|---|---|---|
| **M1: Platform & Tools** | FastAPI, database, seed data, tools, MCP server, approvals/audit backend, chat UI, fault injection, traffic simulator | C4, C13, must-haves (compose, simulator), C3 (UI build) |
| **M2: Agent & Knowledge** | LangGraph agent, LLM adapter (2 models), guardrails, policy RAG, memory, prompt versions, Reflexion, single-vs-multi ablation, shadow/A-B, drift | C2, C5, C6, C7, C8, C11 |
| **M3: Quality, Observability & Security** | Eval runner + metrics, CI gate, LLM judge + kappa, OTel collector + Grafana/Tempo/Loki/Prometheus, dashboards, alerts, MAESTRO threat model, red teaming, secret scanning | C9, C10, C12 |

**Shared by all three:** writing eval cases (each writes cases for their area), human labels for the judge, user testing (5+ users), RCAs, demo rehearsal, exam prep. Everyone must be able to explain the whole system on the written exam.

### Priority order if time runs short (from spec §21)
1. One-command `docker compose up --build` + no secrets in git *(missing = total capped at 50)*
2. End-to-end agent with reliable tools and approval gates
3. Eval set + reproducible runner
4. Traffic simulator (300+ sessions, injected faults) feeding the live monitoring stack *(must-have)*
5. Security / adversarial tests
6. Retrieval measurement, model comparison, improvement experiments
7. UI polish, multi-agent experiment

---

## Day 0 (today, 1 hour together): contracts

Agree on these and commit them to `main` **before** splitting up, so the three streams integrate. Done items are scaffolded in the repo; see [docs/contracts.md](docs/contracts.md). The team still needs to review them together.

- [x] Repo layout (spec §17) and branch rule: feature branches → PR → `main`, merge at least daily
- [x] `app/tools/schemas.py`: Pydantic input/output models + error codes for all 8 tools (M1 drafts, M2 reviews)
- [x] `AgentState` fields (spec §6) (M2 drafts)
- [x] Eval case JSON schema (spec §13) (M3 drafts)
- [x] Span/metric naming convention: `orderpilot.node`, `orderpilot.tool`, `gen_ai.*` attributes, `prompt_version`, `model` (M3 drafts)
- [x] `.env.example`, `.gitignore`, gitleaks pre-commit (M3)
- [ ] Pick the 2 candidate models + API keys in each person's local `.env` (never committed)

---

## Day-by-day tasks

### Day 1: Working foundation
**Integration goal (end of day):** "Where is ORD-1042?" answered from the DB, inside `docker compose up`.

| M1 | M2 | M3 |
|---|---|---|
| `compose.yaml` + Dockerfile (app, postgres) | LangGraph skeleton: `classify_request → retrieve_order → compose_response` | Eval runner skeleton: load cases, run agent, record tool calls + outputs to `evals/results/` |
| Postgres schema (all 9 tables, spec §8) | LLM provider adapter (model A + model B behind one interface) | Write 10 tracking eval cases |
| Synthetic seed: ≥ 5 customers, ≥ 40 orders covering every status/edge | Step counter + max-steps guard (8) | Add Grafana, Tempo, Loki, Prometheus, OTel collector to compose (empty dashboards OK) |
| FastAPI `/chat` with demo-identity header → `customer_id` from session only | Prompt v1 in `prompts/v1/` | gitleaks in pre-commit + CI |
| Tools: `get_order`, `get_tracking_status` with ownership check, timeouts, structured errors | | |

### Day 2: Tools, MCP, RAG
**Integration goal:** agent calls tools **via MCP** and picks the right tool for all four intents.

| M1 | M2 | M3 |
|---|---|---|
| Tools: `check_cancellation_eligibility`, `check_refund_eligibility`, `create_support_case`, `search_policy` wrapper | Full graph nodes (spec §6): `decide_next_step`, `validate_action`, `create_escalation`, conditional routing | Write 10 cancellation + 10 refund cases |
| MCP server (FastMCP) exposing safe tools; document names, schemas, permissions, errors | Policy docs (5 policies, versioned, with sections) in `data/policies/` | Metrics: tool recall, precision, parameter accuracy, task success, approval safety, latency, cost |
| Retry policy: 1–2 retries on `TOOL_TIMEOUT`/`DEPENDENCY_UNAVAILABLE` only | Chunking + vector store (Chroma/FAISS or pgvector), source IDs in results | OTel SDK in app: request span + helper decorators for nodes/tools/LLM |
| Fault-injection flags on tools (timeout, 500, malformed, latency) via env/header | Write 30+ retrieval queries with gold passages | |

### Day 3: Approval, memory, UX, all scenarios
**Integration goal:** all 4 scenarios work end to end; no cancellation/refund can execute without approval.

| M1 | M2 | M3 |
|---|---|---|
| `approvals` flow: bind session + order + action + amount + params + expiry; re-approve if params change | `request_approval` + `execute_action` nodes (LangGraph interrupt) | Write 10 complaint/escalation cases + 10 edge/adversarial/tool-failure cases (≥ 20%) |
| Action tools: `request_cancellation`, `issue_simulated_refund` (require `approval_id`) | Memory: session context, case memory, write/read/expiry rules, customer isolation filter | Create held-out split (≥ 20% of cases, never used in prompts/exemplars) |
| Append-only `audit_events` + escalation package | Citations in responses; confidence estimate + escalation thresholds | Spans for every node, tool, LLM call (tokens, latency, model, prompt version) |
| Chat UI: response, evidence, confidence label, pending action w/ Approve/Reject, case ref, error messages | Retrieval eval: recall@1/3/5 for 2 configs (e.g. dense vs hybrid) → ADR | Customer-isolation + cross-customer access tests |

### Day 4: Evaluation baseline & security
**Integration goal:** reproducible baseline numbers for 2 models × 5 runs saved in the repo.

| M1 | M2 | M3 |
|---|---|---|
| Traffic simulator: 300+ sessions, seeded, mixes scenarios + injected faults, hits live API | Run 2-model comparison (quality, latency, cost/task) → ADR in `docs/adr/` | Full eval run: all cases × 5 runs × 2 models; save raw outputs + config |
| Rate limits + input size limits on API | Input/output guards (injection classifier, policy-consistency check, PII filter) | MAESTRO threat model (`docs/threat_model.md`) |
| Parameterized-query audit; least-privilege DB roles for read vs action tools | Hallucination + fuzz test cases for agent (unknown policy, malformed IDs, long input) | Red team (DeepTeam/Garak + custom): attack success rate **before** guards |
| | First 2 RCAs from failing cases | LLM judge + label definitions; all 3 members hand-label 50 responses |

**Cross-provider comparison (added Day 1):** besides Sonnet 5.5 (A) and Haiku 4.5 (B), run the same eval on `deepseek-v4-pro` (vs Sonnet) and `deepseek-flash` / `gemini-3.8-flash` (vs Haiku) via `OpenAICompatLLM`. The Gemini free tier allows only 20 requests/day, so a full Gemini run needs a billed key; otherwise report DeepSeek only.

### Day 5: Monitoring & improvement
**Integration goal:** simulator traffic visible in Grafana; 3 alerts shown firing; a failing trace traceable to node/tool/model.

| M1 | M2 | M3 |
|---|---|---|
| Run simulator against live stack; save seed, config, run summary | Prompt v2 from RCAs (Reflexion-style lessons) → before/after on held-out | Dashboards as code (provisioned JSON): RPM, error rate, p50/p95, tokens, tool failures, escalation/approval rate, eval pass rate |
| Script: export failing traces → draft eval cases | Shadow mode: v2 runs on copied requests without executing actions; offline comparison | 3 alerts (tool error rate, p95 latency, escalation/failure rate) in Prometheus/Grafana; screenshot firing |
| PII redaction in logs/telemetry (collector processor or app) | Drift test: PSI on intent distribution + KS on request length (baseline vs simulator run) | Cohen's kappa judge vs humans (target ≥ 0.6) |
| | Single-agent vs two-role (Support + Policy Reviewer) ablation on same cases | Red team **after** guards → ASR before/after table |

### Day 6: Hardening, CI, user testing
**Integration goal:** feature freeze at end of day.

| M1 | M2 | M3 |
|---|---|---|
| Clean-clone test: `git clone` → `docker compose up --build` works on another machine | 3rd RCA + final prompt version eval | CI: compact eval suite on every PR; fail on safety regressions/thresholds |
| Fix bugs from user testing | Docs: architecture diagram, ADRs, memory policy, retrieval results | Secret scan of **full git history** (`gitleaks detect`) |
| **All:** user testing with 5+ people (tasks, completion rate, confusion, changes made) | | `make reproduce` target regenerates every reported number |

### Day 7: Rehearsal & report
| All three |
|---|
| Rehearse the 5 demo checks (spec §20): unseen case, broken tool, poisoned policy doc, escalation, reproduce a number |
| Final report: mark each feature implemented / tested / partial / not implemented; every number has model, prompt version, test-set version, run count |
| Written-exam prep: each member explains the other two members' components to the team |
| Buffer for anything that slipped |

---

## Rubric coverage checklist

| Criterion | Pts | Owner | Evidence in repo |
|---|---|---|---|
| C1 Use case | 5 | M2 | `docs/use_case.md`: baseline, why agent, 4 scenarios + numeric targets |
| C2 Design | 7 | M2 | `docs/architecture.md`, `docs/adr/`, 2-model comparison table |
| C3 UX | 5 | M1 | UI autonomy/approve controls, confidence label, failure messages, `docs/user_testing.md` (5+ users) |
| C4 Tools | 7 | M1 | `app/tools/`, `app/mcp_server/`, schema + error docs |
| C5 Orchestration | 7 | M2 | Graph, step limit, loop guard, context budget ADR |
| C6 Memory | 7 | M2 | recall@k on 30+ queries, memory write/expiry/isolation policy, citations |
| C7 Learning | 5 | M2 | Reflexion lessons, before/after on held-out |
| C8 Multi-agent | 6 | M2 | Single vs two-role ablation + persistent shared state |
| C9 Validation | 15 | M3 | 50+ cases, held-out, 5 runs, metrics, fuzz/hallucination, kappa ≥ 0.6, CI gate |
| C10 Monitoring | 12 | M3 (+M1 simulator) | OTel spans, Grafana stack, dashboards as code, 3 firing alerts, drift, shadow, trace→eval export, PII redaction |
| C11 Improvement | 8 | M2 | 3+ RCAs, versioned prompts with evals, A/B or shadow |
| C12 Security | 10 | M3 | MAESTRO, red-team ASR before/after, guards, least privilege, memory isolation, no secrets |
| C13 Human-agent | 6 | M1 | Approval gate on every irreversible action, escalation package, audit log |

**Caps to avoid:** unreproducible numbers (C9 ≤ 2) · stack not running at demo (C10 ≤ 1) · test cases leaked into prompts (C9 ≤ 2) · secret in git history (C12 ≤ 1).

## Daily sync (15 min, every evening)
1. What merged to `main` today
2. Does the integration goal for today pass? If not, what's blocking?
3. Re-assign anything at risk. Protect the priority order above.
