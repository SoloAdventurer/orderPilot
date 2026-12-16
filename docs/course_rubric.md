Agentic AI capstone: evaluation criteria and rubric
Each team picks its own use case and is graded out of 100 on evidence I can run and break, not on claims in the report. Each criterion is scored 0–4 (4 Exemplary, 3 Proficient, 2 Developing, 1 Beginning, 0 Missing); points = weight × level / 4.

Criterion (lecture)

Pts

Full marks require

C1 Use case (L01)

5

Baseline quantified; why an agent, not a fixed workflow; 3–5 key scenarios with numeric targets

C2 Design (L02)

7

Architecture + decision records; 2+ models compared on own evals for quality, latency, cost per task

C3 UX (L03)

5

User controls autonomy; confidence shown; graceful failure; tested with 5+ users

C4 Tools (L04)

7

Typed, validated tools with structured errors, timeouts, retries; 1+ MCP server

C5 Orchestration (L05)

7

Pattern and tool selection justified; context budget; step limits and loop guards

C6 Memory (L06)

7

Retrieval choice measured (recall@k on 30+ queries); write and expiry policy; cited sources

C7 Learning (L07)

5

Exemplars, Reflexion, or fine-tuning, with before/after on held-out data

C8 Multi-agent (L08)

6

Agent count justified (single vs. multi ablation for top marks); persistent shared state

C9 Validation (L09)

15

50+ structured cases (state, conversation, expected tool calls + params), 20% edge/adversarial, held-out split; tool recall, precision, parameter accuracy; 5+ runs per case; hallucination and fuzz tests; LLM judge checked against human labels (kappa ≥ 0.6); evals in CI block regressions

C10 Monitoring (L10)

12

OpenTelemetry spans per node, tool, and LLM call (tokens, latency, version) into Grafana + Tempo/Loki/Prometheus, or a justified Langfuse/Phoenix; dashboards as code; 3+ alerts shown firing; a drift test (PSI or KS); shadow or canary rollout; failing traces exported to evals; PII redacted

C11 Improvement (L11)

8

3+ root-cause analyses; versioned prompts with before/after evals; one A/B, bandit, or shadow experiment

C12 Security (L12)

10

MAESTRO threat model; red teaming (Garak, PyRIT, or DeepTeam) with attack success rate before/after; input/output guards, least-privilege tools, sandboxing; per-user memory isolation

C13 Human-agent (L13)

6

Approval gate on every irreversible action; escalation thresholds with context; audit log

Must-haves (else total capped at 50): one-command docker compose up; eval set in the repo; a traffic simulator (300+ sessions with injected faults) feeding a live monitoring stack; no secrets in git.

Demo checks: I add an unseen test case, break a tool, plant a poisoned document, trigger an escalation, and ask the team to reproduce any reported number. Each failed check drops the related criteria one level.

Caps: numbers that can't be reproduced cap C9 at 2; a stack that isn't running at the demo caps C10 at 1; test cases leaked into prompts cap C9 at 2; a secret in git history caps C12 at 1.

You will have a written exam answering questions on your project. Please prepare for it.
