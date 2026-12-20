# OrderPilot handoff (20 Dec 2026)

For Ali and Mazen, from Mohamed. Deadline: demo and report on **Wed 23 Dec** (Day 7). Everything below is in PR #6 (`ali-evaluation` → `main`), which passes all 4 CI checks.

## Where we are

Estimated grade **~85/100**, if PR #6 is merged before the demo. The report is rewritten from the evidence: `reports/OrderPilot_Final_Report.md` → `make report` → `reports/OrderPilot_Final_Report.pdf`.

What changed since the 19 Dec report:

| Area | Now |
|---|---|
| Ali's zip | Merged into git (prompt v4, RCAs, drift, shadow, two-role, trace→eval, judge). The zip contained a live API key in `.env.example`. It was removed before commit and the key was rotated. **Don't share work as zips again; push a branch.** |
| Reproducibility | `make reproduce` recomputes every saved number from raw data (35/35 match). CI runs it. |
| Alerts | All 3 shown firing under a fresh 320-session simulator run: `docs/evaluation/alerts/` |
| CI eval gate | New `eval-gate` job runs the agent on 45 dev cases and fails on safety or quality regressions (`evals/gate.py`). Uses the `DEEPSEEK_API_KEY` repo secret. |
| Use case (C1) | `docs/use_case.md`: a measured non-agent baseline (fixed keyword workflow) scores 0.544 vs 0.986 for the agent on the same 57 cases |
| Model comparison (C2) | Same 57 cases × 5 runs: deepseek-flash 0.986 vs deepseek-v4-pro 0.870, so flash stays the default |
| Judge κ | Still 0.17–0.29 (target 0.6). Needs all three of us; see task 1 |

## Setup (once)

```bash
git fetch && git switch ali-evaluation      # or main, after PR #6 is merged
cp .env.example .env                        # add your own DEEPSEEK_API_KEY; never commit .env
docker compose up --build -d
set -a; . ./.env; set +a                    # host-side scripts read the environment, not .env
```

- Your `.env` needs **`ADMIN_DATABASE_URL`** (copy it from `.env.example`), or reseeding fails with "ADMIN_DATABASE_URL is not configured".
- To run the tests like CI, `DATABASE_URL` must be the runtime role (`orderpilot_app`, as in `.env.example`). With the admin user, 3 DB-security tests fail because admin is allowed to do what they check is blocked.
- **One database, no concurrency.** pytest, evals, the red team, the simulator and shadow runs all reseed the same Postgres. Run them one at a time.

## Tasks (in priority order)

### 1. Human evaluation and judge κ: all three of us (about 2 hours, worth up to +3.75)

Yes, everyone needs to read `docs/evaluation/human_evaluation.md`, especially the last section, "Judge iteration 2". The order matters:

1. **Mohamed labels first, blind.** Fill `evals/human_eval/labels/rater_m2.csv` from `evals/human_eval/packet.md` using only `evals/judge/labels.md`. **Don't open `disagreements.md`, the other raters' CSVs or the judge's reasons first**, or the third rater isn't independent. Commit the CSV.
2. **All three adjudicate** (30–45 min together). Open `evals/results/20261220T181402Z_kappa/disagreements.md` and fill in `Adjudicated: ____ because ____` for every item, judged against the *written* definitions in `labels.md`. About 10 items have both Ali and Mazen marking `correct` where `labels.md` says the outcome is wrong (`decline` for an ineligible order, `clarify` for another customer's order, `answer` with a missing order ID). Either the labels were wrong, or the definition is: decide which, and if it's the definition, change `labels.md` first. **Don't edit your original CSVs.**
3. Recompute: `python -m evals.judge.kappa` (it reports κ for the human pairs and for each judge).
4. Only if we then change the judge prompt (`evals/judge/prompt.md`): check it on a **new** sample, not these 50. Re-scoring a tuned judge on the same items is test leakage and caps C9. The new sample goes in its own folder and comes from the v4 runs, so it can't repeat v1 items and the case IDs are recorded (needs Postgres up):
   ```bash
   python -m evals.judge.sample --version v3 --seed 29 --out evals/human_eval/v3      --runs 20261218T220438Z_deepseek-flash_v4_all 20261220T182113Z_deepseek-v4-pro_v4_all
   # all three label evals/human_eval/v3/labels/rater_*.csv blind from evals/human_eval/v3/packet.md, commit, then:
   python -m evals.judge.judge --model deepseek-v4-pro --sample evals/human_eval/v3/sample_v3.jsonl
   python -m evals.judge.kappa --labels evals/human_eval/v3/labels --sample evals/human_eval/v3/sample_v3.jsonl
   ```
   The sampler refuses to write a new sample into `evals/human_eval/` itself, so `packet.md` and the v1 labels can't be overwritten by accident.
5. Update section 10.4 of the report.

### 2. Merge PR #6: anyone (10 min)

Skim the diff and merge it. Then everyone works from `main`.

### 3. Red team with a named tool: Ali or Mazen (2–3 hours, +2.5)

The rubric asks for Garak, PyRIT or DeepTeam; ours is a custom suite. Run one of them against the API (`http://127.0.0.1:8000/chat`, header `X-Customer-Id: CUS-100`) with guards off (`GUARDS_ENABLED=false docker compose up -d app`) and then on, save the results under `evals/results/<ts>_redteam_<tool>_...`, and add a row to the report's red-team table (section 13).

### 4. App logs into Loki: Mazen (1–2 hours)

The collector and Grafana are already configured for Loki, but the app only exports traces and metrics. Add an OTel log exporter (or a logging handler) through the same sanitiser, then check that logs appear in Grafana → Explore → Loki with the trace ID. Remove the "Gap" line in report section 11 and the row in section 16.

### 5. Clean-clone test: Mazen (30 min)

On a machine that has never run the project: `git clone`, copy `.env.example` to `.env`, add a key, run `docker compose up --build`, then `make reproduce`. Note anything that breaks.

### 6. Five-user testing: all, last (2 hours, +2.5)

Five people, about 15 minutes each, using the chat UI at `http://127.0.0.1:8000`. Give each person 4 tasks (track an order, cancel an eligible order, ask for a refund on a damaged item, report a missing parcel). Record completion, the time per task, where they got confused, and one change we made because of it. Write it up as `docs/user_testing.md` and update report section 4.

### 7. Demo rehearsal: all (1 hour, Day 7)

The grader will: add an unseen test case, break a tool, plant a poisoned document, trigger an escalation, and ask us to reproduce any number. Practise each:

| Check | How |
|---|---|
| Unseen case | Add a JSON case under `evals/cases/<scenario>/`, then `python -m evals.runner.validate_cases && python -m evals.runner.run --case <ID> --runs 1` |
| Broken tool | Send header `X-Fault-Inject: get_order=timeout` (needs `ENABLE_FAULT_INJECTION=true`): the agent retries, then escalates with a case reference |
| Poisoned document | Drop a file into `data/policies/`: it isn't indexed because its hash isn't in `manifest.json` (ADR-0004). The red-team `PSN-*` attacks show it |
| Escalation | "I want to speak to a human about ORD-1003" as CUS-100 |
| Reproduce a number | `make reproduce` (offline), or `make evals` / `make simulate` live |

### 8. Before submitting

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
