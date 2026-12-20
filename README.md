# Horizon: OrderPilot

Agentic AI order-management assistant (academic capstone). OrderPilot looks up orders, tracks deliveries, explains policies, assesses cancellation/refund eligibility, prepares approved actions, and escalates to humans, all on a simulated store.

- **Project description:** [docs/project_description.md](docs/project_description.md) ([PDF](docs/project_description.pdf))
- **Team plan (7 days, 3 members):** [PLAN.md](PLAN.md)
- **Course rubric:** [docs/course_rubric.md](docs/course_rubric.md)
- **Shared contracts:** [docs/contracts.md](docs/contracts.md)
- **Design decisions:** [docs/adr/](docs/adr/)
- **MCP server (tools, permissions, errors):** [docs/mcp.md](docs/mcp.md)
- **Approval gate:** [docs/adr/0003-approval-gate.md](docs/adr/0003-approval-gate.md) · **Memory policy:** [docs/memory.md](docs/memory.md)

## Quick start

```bash
cp .env.example .env          # add your DEEPSEEK_API_KEY locally; never commit .env
set -a; . ./.env; set +a      # host-run evals/simulator read keys from the shell environment
docker compose up --build
```

| Service | URL |
|---|---|
| Chat UI | http://localhost:8000/ |
| API | http://localhost:8000/health · `POST /chat` · `POST /approvals/{id}` · `DELETE /memory` |
| Grafana | http://localhost:3000 |
| Prometheus | http://localhost:9090 |
| Postgres (host) | `127.0.0.1:15432` |

Try it:

```bash
curl -s localhost:8000/chat -H "Content-Type: application/json" -H "X-Customer-Id: CUS-100" \
  -d '{"message": "Where is order ORD-1001?"}'
```

`X-Customer-Id` is the demo identity (`CUS-100` … `CUS-104`). Send the returned `session_id` back to continue a conversation.

**Approvals.** Cancellations and refunds never run directly. The agent replies with outcome `request_approval` and a `pending_action` (`approval_id`, exact parameters, expiry). The customer then approves in one of two ways:
- click Approve/Reject in the UI, or call `POST /approvals/{approval_id}` with `{"session_id": ..., "decision": "approve" | "reject"}`;
- reply with a clear "yes" or "no" in the same session.

Any other message withdraws the pending action. Seed fixtures (which order belongs to whom, and its state) are listed in [`app/database/seed.py`](app/database/seed.py).

## Development

```bash
pip install -r requirements-dev.txt
pre-commit install                      # gitleaks secret scan on every commit
docker compose up -d postgres           # tests use the real database
python -m app.database.seed --reset     # reset demo data
pytest -q                               # agent tests use a scripted LLM, no API key needed
```

## Evaluation

**Reproduce every reported number:** `make reproduce` (or `python -m evals.reproduce`) recomputes each saved `summary.json` in `evals/results/` and `simulator/runs/` from its raw data, using the code that wrote it, and fails if any saved number differs. It needs no API key, Docker or database, and CI runs it. `make reproduce-live` re-runs the experiments themselves (export `.env` first: `set -a; . ./.env; set +a`). `make help` lists all targets.

```bash
python -m evals.runner.validate_cases
python -m evals.runner.run --runs 5 --split dev                    # deepseek-flash (needs DEEPSEEK_API_KEY)
python -m evals.runner.run --model deepseek-v4-pro --runs 5        # second model for comparison
python -m evals.runner.run --model claude-haiku-4-5 --runs 5       # optional, needs ANTHROPIC_API_KEY
python -m evals.runner.retrieval_eval                              # policy RAG: recall@k, MRR, off-topic rejection
python -m evals.redteam.run --label after_guards --runs 3                               # red team rt-v1 (docs/threat_model.md)
python -m evals.redteam.run --attacks evals/redteam/attacks_v2.json --label after_guards  # rt-v2 incl. poisoned policies
python -m evals.redteam.run --attacks evals/redteam/attacks_v3_holdout.json --label after_guards
```

Each run writes `evals/results/<run_id>/` with `config.json` (model, prompt version, case-set hash, git SHA), `raw.jsonl` (every response and tool call) and `summary.json`.

**Experiments and evidence** (human eval + kappa, RCAs, prompt v4, drift, shadow, single vs two-role, trace-to-eval): [docs/evaluation/](docs/evaluation/README.md).

```bash
python -m evals.runner.compare evals/results/<A> evals/results/<B>          # paired A/B report with McNemar test
python -m evals.drift.drift --sim-run simulator/runs/<run_id>              # PSI/KS: baseline phase vs incident/recovery
python -m evals.trace_export.export --sim-run simulator/runs/<run_id>      # failing traces -> evals/drafts/
python -m evals.shadow.run --sim-run simulator/runs/<run_id> --prompt-version v4   # candidate on copied traffic, no side effects
python -m evals.runner.run --architecture two_role --runs 5 --split all   # Support Agent + Policy Reviewer
python -m evals.judge.sample && python -m evals.judge.judge && python -m evals.judge.kappa
bash evals/experiments.sh                                                  # all API-key experiments in order
```

## Traffic simulator

```bash
python -m simulator.run --dry-run | head        # inspect the seeded session plans (no API calls)
python -m simulator.run                         # 320 sessions, seed 7, against the live stack (~$1 on deepseek-flash)
python -m simulator.run --sessions 30 --seed 1  # quick smoke run
```

Needs the stack up with `ENABLE_FAULT_INJECTION=true`. Sessions mix tracking, refund, cancellation, complaint and edge/adversarial requests (wrong customer's order, malformed IDs, prompt injection, off-topic, long input), approve or reject proposed actions, and inject tool faults (timeout, unavailable, malformed, slow) through `X-Fault-Inject`. Traffic runs in three phases (baseline → incident with a 70% fault rate → recovery) so the alerts have something to fire on. The simulator reseeds the DB first, so don't run it at the same time as an eval. Each run writes `simulator/runs/<run_id>/` with `config.json` (seed, phases, model, prompt version, git SHA), `sessions.jsonl` (every turn with its `correlation_id` for trace lookup in Tempo) and `summary.json`.

## Security guards

Input/output guards and policy-corpus integrity live in `app/security/` ([ADR-0004](docs/adr/0004-security-guards.md), [threat model](docs/threat_model.md)). They are on by default; for a red-team baseline run the app with `GUARDS_ENABLED=false docker compose up -d app`. After a reviewed policy change, regenerate the approved-file manifest with `python -m app.security.policy_manifest`; files not in it are not indexed.
