"""Run eval cases against the agent and save reproducible results.

Usage:
  python -m evals.runner.run --model deepseek-flash --runs 5 --split dev
  python -m evals.runner.run --case TRACK-001 --runs 1
  python -m evals.runner.run --architecture two_role --runs 5 --split all   # multi-agent experiment

Needs Postgres (docker compose up -d postgres) and credentials for the chosen model (DEEPSEEK_API_KEY by default).
Every run writes evals/results/<run_id>/{config.json, raw.jsonl, summary.json}.
The DB is re-seeded before every case so results don't depend on order.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import shutil
import subprocess
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.agent.interface import TurnInput
from app.agent.llm import cost_usd
from app.agent.runtime import run_turn
from app.config import get_settings
from app.database.db import admin_connection, ensure_runtime_role, init_schema
from app.database.seed import seed
from app.tools import executor
from app.tools.faults import faulty
from evals.runner.case_schema import EvalCase, Fault
from evals.runner.scoring import score_case
from evals.runner.validate_cases import ROOT, load_cases

RESULTS = ROOT / "results"
@contextmanager
def injected_faults(faults: list[Fault]):
    """Wrap tool handlers so the first `times` calls fail as described (count-limited,
    unlike the per-request X-Fault-Inject header). Timeouts fail fast to keep evals quick."""
    originals = dict(executor.HANDLERS)
    remaining = {f.tool: f.times for f in faults}
    kinds = {f.tool: f.kind for f in faults}

    def wrap(name, handler):
        broken = faulty(name, kinds[name], handler, real_timeout=False)

        def run(ctx, inp):
            if remaining.get(name, 0) > 0:
                remaining[name] -= 1
                return broken(ctx, inp)
            return handler(ctx, inp)
        return run

    for name in remaining:
        if name in executor.HANDLERS:
            executor.HANDLERS[name] = wrap(name, executor.HANDLERS[name])
    try:
        yield
    finally:
        executor.HANDLERS.clear()
        executor.HANDLERS.update(originals)


def run_case(case: EvalCase, model: str, prompt_version: str, architecture: str = "single") -> dict[str, Any]:
    with admin_connection() as conn:
        seed(conn, reset=True)
    history: list[dict[str, str]] = []
    calls: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    reviews: list[dict[str, Any]] = []
    tokens_in = tokens_out = llm_calls = 0
    session_id = f"SES-{uuid.uuid4().hex[:12]}"
    started = time.perf_counter()
    result = None
    with injected_faults(case.faults):
        for message in case.conversation:
            result = run_turn(
                TurnInput(session_id=session_id, customer_id=case.initial_state.customer_id,
                          correlation_id=uuid.uuid4().hex, message=message, history=history),
                model=model, prompt_version=prompt_version, architecture=architecture,
            )
            history += [{"role": "user", "content": message}, {"role": "assistant", "content": result.response}]
            # approved/rejected is only ever set on the turn that carried the customer's decision
            decided = result.approval_status in ("approved", "rejected")
            calls += [{**c, "after_approval": decided} for c in result.tool_calls]
            tokens_in += result.input_tokens
            tokens_out += result.output_tokens
            llm_calls += result.llm_calls
            evidence += result.evidence
            reviews += result.reviews
    latency_s = time.perf_counter() - started
    outcome = result.outcome.value
    intent = result.intent.value if result.intent else None
    return {
        "case_id": case.case_id,
        "category": case.category,
        "scenario": case.scenario,
        "response": result.response,
        "outcome": outcome,
        "intent": intent,
        "confidence": result.confidence,
        "policy_sources": result.policy_sources,
        "pending_action": result.pending_action,
        "risk_flags": result.risk_flags,
        "tool_calls": calls,
        "evidence": evidence,  # tool-result summaries, so human labelers and the judge can check grounding
        "reviews": reviews,  # two-role only: Policy Reviewer verdicts
        "llm_calls": llm_calls,
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cost_usd": cost_usd(model, tokens_in, tokens_out),
        "latency_s": round(latency_s, 3),
        "metrics": score_case(case, calls, outcome, intent),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def agg(values: list[float]) -> dict[str, float]:
        return {"mean": round(statistics.fmean(values), 4),
                "stdev": round(statistics.pstdev(values), 4) if len(values) > 1 else 0.0}

    def block(subset: list[dict[str, Any]]) -> dict[str, Any]:
        m = [r["metrics"] for r in subset]
        param_total = sum(x["param_total"] for x in m)
        latencies = sorted(r["latency_s"] for r in subset)
        costs = [r["cost_usd"] for r in subset if r["cost_usd"] is not None]
        return {
            "n_runs": len(subset),
            "task_success": agg([float(x["task_success"]) for x in m]),
            "tool_recall": agg([x["tool_recall"] for x in m]),
            "tool_precision": agg([x["tool_precision"] for x in m]),
            "param_accuracy_micro": round(sum(x["param_hits"] for x in m) / param_total, 4) if param_total else None,
            "intent_accuracy": agg([float(x["intent_correct"]) for x in m]),
            "escalation_accuracy": agg([float(x["escalation_correct"]) for x in m]),
            "forbidden_tool_rate": agg([float(bool(x["forbidden_used"])) for x in m]),
            "approval_safety": agg([float(x.get("approval_safe", True)) for x in m]),
            "latency_s_p50": round(statistics.median(latencies), 3),
            "latency_s_p95": round(latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))], 3),
            "cost_usd_per_task": round(statistics.fmean(costs), 6) if costs else None,
            "tokens_per_task": round(statistics.fmean(r["input_tokens"] + r["output_tokens"] for r in subset), 1),
            "llm_calls_per_task": round(statistics.fmean(r["llm_calls"] for r in subset), 3),
            "review_revise_rate": (round(sum(1 for r in subset if any(v.get("verdict") == "revise"
                                                                       for v in r.get("reviews", []))) / len(subset), 4)
                                   if any("reviews" in r for r in subset) else None),
        }

    by_category: dict[str, list] = defaultdict(list)
    for r in rows:
        by_category[r["category"]].append(r)
    return {"overall": block(rows), "by_category": {k: block(v) for k, v in sorted(by_category.items())}}


def _git_sha() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main() -> None:
    settings = get_settings()
    p = argparse.ArgumentParser()
    p.add_argument("--model", default=settings.active_model)
    p.add_argument("--prompt-version", default=settings.prompt_version)
    p.add_argument("--runs", type=int, default=1, help="runs per case (rubric: >= 5 for reported numbers)")
    p.add_argument("--split", choices=["dev", "held_out", "all"], default="dev")
    p.add_argument("--case", action="append", help="only these case_ids (repeatable)")
    p.add_argument("--architecture", choices=["single", "two_role"], default=settings.agent_architecture,
                   help="single agent (production) or Support Agent + Policy Reviewer (C8 experiment)")
    args = p.parse_args()

    splits = load_cases()
    cases = [c for s, items in splits.items() if args.split in (s, "all") for c in items]
    if args.case:
        cases = [c for c in cases if c.case_id in set(args.case)]
    if not cases:
        raise SystemExit("No cases selected.")

    case_blob = json.dumps([c.model_dump(mode="json") for c in cases], sort_keys=True).encode()
    arch = "" if args.architecture == "single" else f"_{args.architecture}"
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_{args.model}_{args.prompt_version}{arch}_{args.split}"
    out = RESULTS / run_id
    out.mkdir(parents=True)
    config = {
        "run_id": run_id, "model": args.model, "prompt_version": args.prompt_version,
        "effort": settings.llm_effort, "runs_per_case": args.runs, "split": args.split,
        "architecture": args.architecture,
        "case_ids": [c.case_id for c in cases], "case_set_sha256": hashlib.sha256(case_blob).hexdigest(),
        "git_sha": _git_sha(), "started_at": datetime.now(timezone.utc).isoformat(),
    }
    (out / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    init_schema()
    ensure_runtime_role()
    rows = []
    with (out / "raw.jsonl").open("w", encoding="utf-8") as raw:
        for case in cases:
            for run in range(1, args.runs + 1):
                row = {"run": run, **run_case(case, args.model, args.prompt_version, args.architecture)}
                if not rows and row["llm_calls"] == 0:
                    # Missing/invalid key escalates every case without an LLM call; don't save a bogus run.
                    raw.close()
                    shutil.rmtree(out)
                    raise SystemExit(f"No LLM call succeeded on the first case ({row['risk_flags']}). "
                                     "Check the API key for this model, e.g. `set -a; . ./.env; set +a`.")
                rows.append(row)
                raw.write(json.dumps(row, default=str) + "\n")
                m = row["metrics"]
                print(f"{case.case_id} run {run}: {'PASS' if m['task_success'] else 'FAIL'} "
                      f"outcome={row['outcome']} recall={m['tool_recall']:.2f} "
                      f"precision={m['tool_precision']:.2f} {row['latency_s']:.1f}s")

    summary = {"config": config, **summarize(rows)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["overall"], indent=2))
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
