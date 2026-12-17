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
cp .env.example .env          # add your ANTHROPIC_API_KEY locally; never commit .env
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

```bash
python -m evals.runner.validate_cases
python -m evals.runner.run --runs 5 --split dev                    # needs ANTHROPIC_API_KEY
python -m evals.runner.run --model claude-haiku-4-5 --runs 5       # second model for comparison
python -m evals.runner.run --model deepseek-v4-pro --runs 5        # cross-provider (needs DEEPSEEK_API_KEY)
python -m evals.runner.retrieval_eval                              # policy RAG: recall@k, MRR, off-topic rejection
```

Each run writes `evals/results/<run_id>/` with `config.json` (model, prompt version, case-set hash, git SHA), `raw.jsonl` (every response and tool call) and `summary.json`.
