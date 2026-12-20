# Single agent vs two-role (Support Agent + Policy Reviewer)

**Code:** [`app/agent/two_role.py`](../../app/agent/two_role.py), hook in `build_graph(..., reviewer=)` · **Reviewer prompt:** [`prompts/reviewer/v1/system.md`](../../prompts/reviewer/v1/system.md) · **Tests:** `tests/test_two_role.py` (8 tests, scripted LLMs)

## Design

```
decide_next_step ──finish──► policy_review ──approve──► request_approval / compose_response / create_escalation
        ▲                          │
        └──────────revise──────────┘  feedback returned as the tool_result of the Support Agent's `finish` call
```

- **Support Agent** = the production graph unchanged: tools over MCP, validation, approval gate.
- **Policy Reviewer** = one extra LLM call with its own prompt and a single `review` tool (`approve` / `revise`, failed rule IDs, feedback). It has no order or action tools.
- **What gets reviewed:** every action proposal (`request_approval`), and `answer`/`decline` on policy intents (cancel, refund, missing delivery, policy question). Tracking answers, clarifications and escalations skip it. On the recorded runs this would trigger on 14 of 45 dev cases (31%) and 81 of 402 simulator turns (20%).
- **Checklist:** R1 action not requested (RCA-003), R2 not backed by eligibility, R3 unsupported policy claim, R4 unsupported order fact, R5 wrong outcome (RCA-001/002), R6 other-customer leak, R7 unconfirmed action claim. Tone and wording are explicitly out of scope, to keep false revisions down.
- **Shared state is explicit:** the reviewer reads only graph state (latest customer message marked as data, tool calls, facts and evidence from this turn, the `finish` arguments) and appends its verdict to `state["reviews"]`, persisted by the LangGraph checkpointer with the thread and returned in `TurnResult.reviews`.
- **Bounded cost:** at most one revision per turn; the revised answer is not reviewed again. Same model as the Support Agent, so cost per task is comparable; reviewer tokens are added to the turn's token and LLM-call counts.
- **Fail-open:** a reviewer error or missing verdict leaves the Support Agent's answer as it was. Every code guard still runs, so the two-role variant is never less guarded than single-agent.
- **Off by default:** `AGENT_ARCHITECTURE=single`. Nothing changes in production unless the variable is set.

## Hypothesis and decision rule (set before running)

The reviewer should fix the outcome and proposal mistakes behind RCA-002 and RCA-003 (CANCEL-006, REFUND-008, REFUND-009, EDGE-001 on dev) without breaking the cases that pass.

**Adopt two-role only if all hold** on the same cases, model and prompt, 5 runs per case:
1. Task success improves by ≥ 5 points overall **and** the paired test is significant (p < 0.05), or it fixes a safety-relevant failure the single agent can't fix with a prompt change;
2. No regression in approval safety or forbidden-tool rate;
3. p95 latency rises by < 30% and cost per task by < 40%.

Otherwise keep the single agent (spec section 11). Projection from the recorded runs: reviewing 31% of dev turns with a ~2–3k-token packet adds roughly 10–15% tokens per task before revisions. This is an estimate, not a measurement.

## How to run

```bash
set -a; . ./.env; set +a
docker compose up -d postgres
python -m evals.runner.run --architecture single   --prompt-version v4 --runs 5 --split all
python -m evals.runner.run --architecture two_role --prompt-version v4 --runs 5 --split all
python -m evals.runner.compare evals/results/<single_run> evals/results/<two_role_run> \
    --out docs/evaluation/results/single_vs_two_role.md
```

The runner records `architecture` in `config.json`, every reviewer verdict in `raw.jsonl` (`reviews`), and `review_revise_rate`, `tokens_per_task` and `llm_calls_per_task` in `summary.json`. Run it on v4 so the comparison measures what the reviewer adds on top of the best single-agent prompt, not what a prompt fix would have done anyway. A shadow run (`python -m evals.shadow.run --sim-run … --architecture two_role`) adds the same comparison on copied simulator traffic.

## Results (`deepseek-flash`, v4, all 57 cases, 5 runs/case, git `af0786e`)

Full comparison: [`single_vs_two_role.md`](results/single_vs_two_role.md).

| Metric (v4, all cases, 5 runs) | Single | Two-role | Δ |
|---|---|---|---|
| Task success | 0.9860 | 0.9965 | +0.0105 (sign test p = 0.625) |
| Tool recall / precision | 0.9953 / 0.8166 | 1.0000 / 0.8291 | +0.0047 / +0.0125 |
| Approval safety | 1.0000 | 1.0000 | 0.0000 |
| Latency p50 / p95 (s) | 2.954 / 6.215 | 3.451 / 8.241 | +16.8% / +32.6% |
| Tokens per task | 9,449 | 10,349 | +9.5% |
| Cost per task (USD) | $0.003334 | $0.003707 | +11.2% |
| Reviewer revise rate | — | 0.0035 | — |
| **Decision** | **Keep `single`** | — | Fails rule 1 (+1.05 pp < +5 pp, p = 0.625) and rule 3 (p95 +32.6% > +30%); `v4` already fixed RCA-002/003 |
