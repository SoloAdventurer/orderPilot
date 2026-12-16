# Horizon: OrderPilot

Agentic AI order-management assistant (academic capstone). OrderPilot looks up orders, tracks deliveries, explains policies, assesses cancellation/refund eligibility, prepares approved actions, and escalates to humans, all on a simulated store.

- **Project description:** [docs/project_description.md](docs/project_description.md) ([PDF](docs/project_description.pdf))
- **Team plan (7 days, 3 members):** [PLAN.md](PLAN.md)
- **Course rubric:** [docs/course_rubric.md](docs/course_rubric.md)
- **Shared contracts:** [docs/contracts.md](docs/contracts.md)

## Quick start

```bash
cp .env.example .env          # fill in your API key locally; never commit .env
docker compose up --build     # API on http://localhost:8000/health
```

## Development

```bash
pip install -r requirements-dev.txt
pre-commit install            # gitleaks secret scan on every commit
python -m evals.runner.validate_cases
pytest -q
```
