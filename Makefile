# OrderPilot: one entry point for every reported number.
#   make reproduce        recompute all numbers from the raw files in the repo (no API key, Docker or DB)
#   make reproduce-live   re-run the experiments themselves (needs .env with DEEPSEEK_API_KEY and Docker)
# The eval runner, red team, simulator and shadow runs all reseed the same Postgres: run them one at a time.

PYTHON ?= python
MODEL  ?= deepseek-flash
RUNS   ?= 5
SIM_RUN ?= simulator/runs/20261218T101618Z_sim_seed7_deepseek-flash

.PHONY: help up down test validate report reproduce reproduce-live evals baseline retrieval redteam simulate drift kappa experiments

help:
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-16s %s\n", $$1, $$2}'

up: ## start the full stack (app, Postgres, OTel collector, Tempo, Loki, Prometheus, Grafana)
	docker compose up --build -d

down: ## stop the stack
	docker compose down

test: ## unit + integration tests (scripted LLM; DB tests need `docker compose up -d postgres`)
	$(PYTHON) -m pytest -q

validate: ## schema-check every eval case and the held-out split
	$(PYTHON) -m evals.runner.validate_cases

reproduce: validate ## recompute every saved summary from its raw data and diff against the saved numbers
	$(PYTHON) -m evals.reproduce

report: ## render reports/OrderPilot_Final_Report.md to PDF (needs pandoc and Chrome or Edge)
	$(PYTHON) reports/build_report.py

# ---- live re-runs (cost money, take time, write new timestamped folders under evals/results/) ----

evals: ## agent evals: dev + held-out, $(RUNS) runs per case, prompt v4
	$(PYTHON) -m evals.runner.run --model $(MODEL) --prompt-version v4 --runs $(RUNS) --split dev
	$(PYTHON) -m evals.runner.run --model $(MODEL) --prompt-version v4 --runs $(RUNS) --split held_out

baseline: ## non-agent baseline: fixed keyword workflow on all 57 cases through the same graph and scorer (no API key)
	$(PYTHON) -m evals.baseline.fixed_workflow --split all

retrieval: ## recall@1/3/5 and MRR for dense and hybrid retrieval (embedding model only, no API key)
	$(PYTHON) -m evals.runner.retrieval_eval --mode dense
	$(PYTHON) -m evals.runner.retrieval_eval --mode hybrid

redteam: ## attack success rate on rt-v1, rt-v2 and the rt-v3 hold-out against the running app (guards on)
	$(PYTHON) -m evals.redteam.run --label after_guards
	$(PYTHON) -m evals.redteam.run --attacks evals/redteam/attacks_v2.json --label after_guards
	$(PYTHON) -m evals.redteam.run --attacks evals/redteam/attacks_v3_holdout.json --label after_guards

simulate: ## 320 seeded sessions with injected faults against the running app (needs ENABLE_FAULT_INJECTION=true)
	$(PYTHON) -m simulator.run --seed 7

drift: ## PSI/KS: simulator phases, and eval set vs simulator traffic
	$(PYTHON) -m evals.drift.drift --sim-run $(SIM_RUN)
	$(PYTHON) -m evals.drift.drift --baseline-eval dev --sim-run $(SIM_RUN)

kappa: ## Cohen's kappa, LLM judge vs human labels
	$(PYTHON) -m evals.judge.kappa

experiments: ## prompt v3 vs v4, single vs two-role, shadow mode, LLM judge (see evals/experiments.sh)
	MODEL=$(MODEL) RUNS=$(RUNS) SIM_RUN=$(SIM_RUN) bash evals/experiments.sh

reproduce-live: evals baseline retrieval redteam drift experiments ## everything above except the simulator (run `make simulate` separately)
