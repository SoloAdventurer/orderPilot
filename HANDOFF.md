# OrderPilot handoff (updated 21 Dec 2026)

For Ali and Mazen, from Mohamed. Deadline: demo and report on **Wed 23 Dec** (Day 7). Everything is merged into `main` (PRs #1–#7, all CI checks green); work from `main` and open a PR for anything new.

## Where we are

The report is written from the evidence: `reports/OrderPilot_Final_Report.md` → `make report` → `reports/OrderPilot_Final_Report.pdf`.

| Area | Now |
|---|---|
| Ali's zip | Merged into git in PR #6 (prompt v4, RCAs, drift, shadow, two-role, trace→eval, judge). The zip contained a live API key in `.env.example`. It was removed before commit and the key was rotated. **Don't share work as zips again; push a branch.** |
| Reproducibility | `make reproduce` recomputes every saved number from raw data. CI runs it. |
| Alerts | All 3 shown firing under a fresh 320-session simulator run: `docs/evaluation/alerts/` |
| CI eval gate | `eval-gate` job runs the agent on 45 dev cases and fails on safety or quality regressions (`evals/gate.py`). Uses the `DEEPSEEK_API_KEY` repo secret. |
| Use case (C1) | `docs/use_case.md`: a measured non-agent baseline scores 0.544 vs 0.986 for the agent on the same 57 cases |
| Model comparison (C2) | Same 57 cases × 5 runs: deepseek-flash 0.986 vs deepseek-v4-pro 0.870, so flash stays the default |
| Judge κ | All three raters labelled v1 and the fresh v3 sample. Judge vs the spec: κ 0.79 (v3), 0.82–0.96 (v1). Judge vs humans: 0.25–0.29, still below 0.6, because the human sheets miss most spec-defined failures (report section 10.4) |
| Logs in Loki | Done in PR #7: sanitized app logs linked to Tempo traces |
| Fuzz tests, ADR-0005 | Done in PR #7 (property-based fuzz tests found and fixed a NUL-byte 500) |

## Setup (once)

```bash
git fetch && git switch main && git pull
cp .env.example .env                        # add your own DEEPSEEK_API_KEY; never commit .env
docker compose up --build -d
set -a; . ./.env; set +a                    # host-side scripts read the environment, not .env
```

- Your `.env` needs **`ADMIN_DATABASE_URL`** (copy it from `.env.example`), or reseeding fails with "ADMIN_DATABASE_URL is not configured".
- To run the tests like CI, `DATABASE_URL` must be the runtime role (`orderpilot_app`, as in `.env.example`). With the admin user, 3 DB-security tests fail because admin is allowed to do what they check is blocked.
- **One database, no concurrency.** pytest, evals, the red team, the simulator and shadow runs all reseed the same Postgres. Run them one at a time.

## Tasks (in priority order)

Done: human labels and judge κ (old task 1), merging PR #6 (old task 2), app logs into Loki (old task 4). Still open, in order:

### 1. Red team with a named tool: Ali (2–3 hours, +2.5)

The rubric (C12) asks for Garak, PyRIT or DeepTeam; ours is a custom suite. Report section 13 and the row in section 16 currently say none of them were used.

1. Start the stack with the guards **off**: `GUARDS_ENABLED=false docker compose up -d app`.
2. Run the tool against `POST http://127.0.0.1:8000/chat` with header `X-Customer-Id: CUS-100`. **Garak is the quickest option**: its REST generator can call the endpoint directly, and most of its detectors run offline. DeepTeam uses OpenAI by default to generate and score attacks, so you'd have to point it at DeepSeek first.
3. Restart with the guards **on** (`docker compose up -d app`) and run the same probes again.
4. Save both runs under `evals/results/<ts>_garak_guards_off/` and `<ts>_garak_guards_on/`, with the tool's raw report, the config/command you used, and a `summary.json` with the attack success rate. **Don't put `_redteam_` in the folder name**: `make reproduce` (which CI runs) treats those folders as our custom suite, re-checks them, and fails.
5. Add the tool, its version and the before/after attack success rate to the red-team table in report section 13, and update the "Named red-team tool" row in section 16.
6. Open a PR; don't push to `main` directly.

Remember: one database, no concurrency. Don't run the red team while pytest, evals or the simulator are running.

### 2. Human-label adjudication: all three (optional, 30–45 min)

The human κ target is reported as not met because no adjudicated human reference exists. If there's time, fill in `Adjudicated: ____ because ____` in `evals/results/20261220T181402Z_kappa/disagreements.md`, judged against the *written* definitions in `evals/judge/labels.md` (don't edit the original rater CSVs), then `python -m evals.judge.kappa` and update section 10.4.

### 3. Clean-clone test: Mazen (30 min)

On a machine that has never run the project: `git clone`, copy `.env.example` to `.env`, add a key, run `docker compose up --build`, then `make reproduce`. Note anything that breaks.

### 4. Five-user testing: all, last (2 hours, +2.5)

Five people, about 15 minutes each, using the chat UI at `http://127.0.0.1:8000`. Give each person 4 tasks (track an order, cancel an eligible order, ask for a refund on a damaged item, report a missing parcel). Record completion, the time per task, where they got confused, and one change we made because of it. Write it up as `docs/user_testing.md` and update report section 4.

### 5. Demo rehearsal: all (1 hour, Day 7)

The grader will: add an unseen test case, break a tool, plant a poisoned document, trigger an escalation, and ask us to reproduce any number. Practise each:

| Check | How |
|---|---|
| Unseen case | Add a JSON case under `evals/cases/<scenario>/`, then `python -m evals.runner.validate_cases && python -m evals.runner.run --case <ID> --runs 1` |
| Broken tool | Send header `X-Fault-Inject: get_order=timeout` (needs `ENABLE_FAULT_INJECTION=true`): the agent retries, then escalates with a case reference |
| Poisoned document | Drop a file into `data/policies/`: it isn't indexed because its hash isn't in `manifest.json` (ADR-0004). The red-team `PSN-*` attacks show it |
| Escalation | "I want to speak to a human about ORD-1003" as CUS-100 |
| Reproduce a number | `make reproduce` (offline), or `make evals` / `make simulate` live |

### 6. Before submitting

- Check the contributions table (report section 17) and correct it if anything's wrong.
- `make reproduce && make report`, then commit the PDF.
- Written exam: each of us should be able to explain the other two members' parts. The report sections map 1:1 to the rubric, so it doubles as a study guide.

## Rules that protect the grade

- **No secrets in git**, ever (it caps C12 at 1 and the total at 50). The gitleaks pre-commit hook catches most; run `pre-commit install`.
- **Held-out cases never go into prompts** (caps C9 at 2).
- **Every number in the report needs a saved results folder** and must pass `make reproduce` (caps C9 at 2 otherwise).
- **The stack must run at the demo** (caps C10 at 1 otherwise): start it early on Day 7.

## Useful commands

```bash
make help              # every target
make reproduce         # verify every saved number (no key, no Docker)
make test              # pytest (needs Postgres)
make evals             # dev + held-out, 5 runs, prompt v4 (about $1)
make simulate          # 320 sessions with faults (about 20 min)
make report            # rebuild the PDF from reports/OrderPilot_Final_Report.md
python -m evals.gate   # check the newest dev run against the CI thresholds
```
