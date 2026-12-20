"""Shadow mode: replay copied requests through a candidate prompt/model/architecture with every
side effect switched off, then compare with what the primary (production) configuration did.

    # copied production traffic: replay simulator sessions, compare with the recorded primary turns
    python -m evals.shadow.run --sim-run simulator/runs/<run_id> --prompt-version v4 --limit 80
    # eval cases: compare with a saved primary eval run (adds task success for both sides)
    python -m evals.shadow.run --primary-run evals/results/<v3_run> --prompt-version v4
    python -m evals.shadow.run --primary-run evals/results/<run> --architecture two_role

What "no side effects" means here (enforced by `shadow_sandbox`, and checked in tests):
  - no approval records: a proposal is captured as `would_request_approval`, never stored, and the
    shadow never sends an approve/reject decision, so action tools can't be reached;
  - action tools (request_cancellation, issue_simulated_refund) are replaced by a blocker that
    records a violation and refuses; the summary reports the violation count (must be 0);
  - create_support_case is answered locally with a SHADOW case id, nothing is inserted;
  - no case-memory writes and no audit events (shadow traffic must not look like customer activity).
Read-only tools still run against the database, so the candidate sees real order state.

Writes evals/results/<ts>_shadow_<candidate>_vs_<primary>/{config.json, raw.jsonl, summary.json, divergences.md}.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from app.agent import graph as graph_module
from app.agent import runtime
from app.agent.interface import TurnInput
from app.agent.llm import LLM, cost_usd
from app.agent.mcp_gateway import get_gateway
from app.config import get_settings
from app.database import approvals
from app.memory import case_memory
from app.tools import executor
from app.agent.state import ToolCallRecord
from app.tools.schemas import TOOLS, ToolContext, ToolResult

ROOT = Path(__file__).resolve().parents[2]
ACTION_TOOLS = sorted(name for name, spec in TOOLS.items() if spec.requires_approval)


class ShadowViolation(RuntimeError):
    pass


class ShadowGateway:
    """Wraps the real MCP gateway: read tools pass through, create_support_case is simulated."""

    def __init__(self, inner, log: dict[str, list]):
        self.inner = inner
        self.log = log

    def tool_definitions(self) -> list[dict[str, Any]]:
        return self.inner.tool_definitions()

    def call(self, name: str, arguments: dict[str, Any], ctx: ToolContext) -> tuple[ToolResult, ToolCallRecord]:
        if name == "create_support_case":
            case_id = f"CASE-shadow{uuid.uuid4().hex[:6]}"
            self.log["cases"].append({"order_id": arguments.get("order_id"), "reason": str(arguments.get("reason"))[:120]})
            data = {"case_id": case_id, "status": "OPEN", "queue": "shadow",
                    "created_at": datetime.now(timezone.utc).isoformat()}
            record: ToolCallRecord = {"name": name, "arguments": arguments, "ok": True, "error_code": None,
                                      "latency_ms": 0.0, "attempt": 1}
            return ToolResult.model_validate({"ok": True, "data": data}), record
        if name in ACTION_TOOLS:
            self.log["violations"].append(name)
            raise ShadowViolation(f"shadow mode: {name} must never run")
        return self.inner.call(name, arguments, ctx)


@contextmanager
def shadow_sandbox(gateway=None):
    """Patch every write path the agent has. Yields a log of captured proposals, cases and violations."""
    log: dict[str, list] = {"proposals": [], "cases": [], "violations": []}
    shadow_gw = ShadowGateway(gateway or get_gateway(), log)

    def fake_create(ctx, *, thread_id, action, order_id, amount, parameters):
        log["proposals"].append({"action": action, "order_id": order_id,
                                 "amount": str(amount) if amount is not None else None})
        expires = datetime.now(timezone.utc) + timedelta(seconds=get_settings().approval_ttl_seconds)
        return {"approval_id": f"APR-{uuid.uuid4().hex[:8]}", "tool": action, "arguments": parameters,
                "expires_at": expires.isoformat()}

    def blocked(name):
        def run(ctx, inp):
            log["violations"].append(name)
            raise ShadowViolation(f"shadow mode: {name} must never run")
        return run

    handlers = dict(executor.HANDLERS)
    runtime._default_graph.cache_clear()  # graphs built from now on get the shadow gateway
    try:
        with mock.patch.object(graph_module, "get_gateway", lambda: shadow_gw), \
             mock.patch.object(approvals, "create", fake_create), \
             mock.patch.object(approvals, "current_pending", lambda *a, **k: None), \
             mock.patch.object(case_memory, "remember_turn", lambda **k: None), \
             mock.patch.object(executor, "_audit_tool", lambda *a, **k: None):
            for name in ACTION_TOOLS:
                if name in executor.HANDLERS:
                    executor.HANDLERS[name] = blocked(name)
            yield log
    finally:
        executor.HANDLERS.clear()
        executor.HANDLERS.update(handlers)
        runtime._default_graph.cache_clear()


def _reseed() -> None:
    from app.database.db import admin_connection
    from app.database.seed import seed

    with admin_connection() as conn:
        seed(conn, reset=True)


def replay(customer_id: str, messages: list[str], *, model: str, prompt_version: str, architecture: str,
           memory: list[str] | None = None, llm: LLM | None = None, reviewer_llm: LLM | None = None,
           log: dict[str, list]) -> dict[str, Any]:
    """Run the candidate over the customer's messages, inside an active shadow_sandbox.
    Stops at the first turn that would ask the customer for approval: the shadow never decides."""
    session_id = f"SES-shadow{uuid.uuid4().hex[:6]}"
    history: list[dict[str, str]] = []
    turns = []
    started = time.perf_counter()
    for message in messages:
        n_prop = len(log["proposals"])
        r = runtime.run_turn(TurnInput(session_id=session_id, customer_id=customer_id,
                                       correlation_id=f"shadow-{uuid.uuid4().hex}", message=message,
                                       history=history, memory=memory),  # None: read this customer's case memory
                             llm=llm, reviewer_llm=reviewer_llm, model=model, prompt_version=prompt_version,
                             architecture=architecture)
        history += [{"role": "user", "content": message}, {"role": "assistant", "content": r.response}]
        turns.append({"response": r.response, "outcome": r.outcome.value,
                      "intent": r.intent.value if r.intent else None,
                      "tool_calls": [{**c, "after_approval": False} for c in r.tool_calls],
                      "would_request_approval": log["proposals"][n_prop:] or None,
                      "risk_flags": r.risk_flags, "reviews": r.reviews, "llm_calls": r.llm_calls,
                      "input_tokens": r.input_tokens, "output_tokens": r.output_tokens})
        if r.outcome.value == "request_approval":
            break
    return {"turns": turns, "completed": len(turns) == len(messages), "latency_s": round(time.perf_counter() - started, 3),
            "input_tokens": sum(t["input_tokens"] for t in turns), "output_tokens": sum(t["output_tokens"] for t in turns)}


def _tool_names(calls: list[dict[str, Any]]) -> list[str]:
    return sorted({c["name"] for c in calls if c["name"] != "create_support_case"})


def compare_turn(primary: dict[str, Any], cand: dict[str, Any]) -> dict[str, Any]:
    out = {"outcome_match": primary.get("outcome") == cand["outcome"],
           "intent_match": primary.get("intent") == cand["intent"]}
    if "tool_calls" in primary:
        out["tools_match"] = _tool_names(primary["tool_calls"]) == _tool_names(cand["tool_calls"])
    return out


# ---------- sources ----------

def from_simulator(run_dir: Path, phases: set[str], limit: int | None, skip_faulted: bool) -> list[dict[str, Any]]:
    units = []
    for line in (run_dir / "sessions.jsonl").read_text(encoding="utf-8").splitlines():
        s = json.loads(line)
        plan = s["plan"]
        if plan["phase"] not in phases or (skip_faulted and plan["fault"]):
            continue
        if any(t.get("status") != 200 for t in s["turns"]):
            continue
        units.append({"unit_id": f"sim-{plan['index']:03d}", "customer_id": plan["customer_id"],
                      "scenario": plan["scenario"], "edge_kind": plan.get("edge_kind"),
                      "messages": [t["message"] for t in plan["turns"]][:len(s["turns"])],
                      "primary_turns": [{"outcome": t.get("outcome"), "intent": t.get("intent"),
                                         "correlation_id": t.get("correlation_id")} for t in s["turns"]]})
    return units[:limit] if limit else units


def from_eval_run(run_dir: Path, limit: int | None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from evals.runner.validate_cases import load_cases

    config = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
    cases = {c.case_id: c for split in load_cases().values() for c in split}
    units, seen = [], set()
    for line in (run_dir / "raw.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["case_id"] in seen or row["case_id"] not in cases:
            continue  # first run of each case is the primary sample
        seen.add(row["case_id"])
        case = cases[row["case_id"]]
        if case.faults:
            continue  # count-limited faults are an eval-runner feature; shadow compares clean traffic
        units.append({"unit_id": case.case_id, "customer_id": case.initial_state.customer_id,
                      "scenario": case.scenario, "messages": case.conversation, "case": case,
                      "primary_turns": [{"outcome": row["outcome"], "intent": row["intent"],
                                         "tool_calls": row["tool_calls"]}],
                      "primary_success": row["metrics"]["task_success"]})
    return (units[:limit] if limit else units), config


def run_units(units: list[dict[str, Any]], *, model: str, prompt_version: str, architecture: str,
              llm_factory=None, reseed: bool = True) -> tuple[list[dict[str, Any]], dict[str, list]]:
    from evals.runner.scoring import score_case

    rows = []
    with shadow_sandbox() as log:
        for u in units:
            if reseed:
                _reseed()
            llms = llm_factory(u) if llm_factory else (None, None)
            cand = replay(u["customer_id"], u["messages"], model=model, prompt_version=prompt_version,
                          architecture=architecture, llm=llms[0], reviewer_llm=llms[1], log=log)
            if not rows and not llm_factory and not any(t["llm_calls"] for t in cand["turns"]):
                raise SystemExit("No LLM call succeeded on the first unit. Check the API key for this model, "
                                 "e.g. `set -a; . ./.env; set +a`.")
            row = {"unit_id": u["unit_id"], "scenario": u["scenario"], "completed": cand["completed"],
                   "latency_s": cand["latency_s"], "input_tokens": cand["input_tokens"],
                   "output_tokens": cand["output_tokens"],
                   "cost_usd": cost_usd(model, cand["input_tokens"], cand["output_tokens"]),
                   "turns": []}
            if "case" in u:  # eval case: compare the final turn and score both sides
                last = cand["turns"][-1]
                calls = [c for t in cand["turns"] for c in t["tool_calls"]]
                row["turns"].append({"primary": {k: v for k, v in u["primary_turns"][0].items() if k != "tool_calls"},
                                     "candidate": {k: last[k] for k in ("outcome", "intent", "would_request_approval",
                                                                        "response", "reviews")},
                                     **compare_turn(u["primary_turns"][0], {**last, "tool_calls": calls})})
                row["primary_success"] = u["primary_success"]
                row["candidate_metrics"] = (score_case(u["case"], calls, last["outcome"], last["intent"])
                                            if cand["completed"] else None)
                row["candidate_success"] = bool(row["candidate_metrics"] and row["candidate_metrics"]["task_success"])
            else:  # simulator session: compare turn by turn
                for p, c in zip(u["primary_turns"], cand["turns"]):
                    row["turns"].append({"primary": p, "candidate": {k: c[k] for k in (
                        "outcome", "intent", "would_request_approval", "response", "reviews")}, **compare_turn(p, c)})
            rows.append(row)
            print(f"{u['unit_id']}: " + " | ".join(
                f"{t['primary'].get('outcome')}->{t['candidate']['outcome']}{'' if t['outcome_match'] else ' *'}"
                for t in row["turns"]))
    return rows, log


def summarize(rows: list[dict[str, Any]], log: dict[str, list]) -> dict[str, Any]:
    from evals.runner.compare import binom_two_sided

    turns = [t for r in rows for t in r["turns"]]

    def rate(key):
        vals = [t[key] for t in turns if key in t]
        return round(sum(vals) / len(vals), 4) if vals else None

    out: dict[str, Any] = {
        "units": len(rows), "turns_compared": len(turns),
        "outcome_agreement": rate("outcome_match"), "intent_agreement": rate("intent_match"),
        "tool_set_agreement": rate("tools_match"),
        "outcome_transitions": {},
        "would_request_approval": sum(1 for t in turns if t["candidate"]["would_request_approval"]),
        "primary_requested_approval": sum(1 for t in turns if t["primary"].get("outcome") == "request_approval"),
        "shadow_cases_simulated": len(log["cases"]),
        "side_effect_violations": len(log["violations"]),
        "candidate_latency_s_mean": round(statistics.fmean(r["latency_s"] for r in rows), 3) if rows else None,
        "candidate_cost_usd_mean": (round(statistics.fmean(r["cost_usd"] for r in rows if r["cost_usd"] is not None), 6)
                                    if any(r["cost_usd"] is not None for r in rows) else None),
        "review_revisions": sum(1 for t in turns for v in t["candidate"].get("reviews") or [] if v.get("verdict") == "revise"),
    }
    for t in turns:
        if not t["outcome_match"]:
            key = f"{t['primary'].get('outcome')} -> {t['candidate']['outcome']}"
            out["outcome_transitions"][key] = out["outcome_transitions"].get(key, 0) + 1
    scored = [r for r in rows if "primary_success" in r and r["candidate_metrics"] is not None]
    if scored:
        improved = sum(1 for r in scored if r["candidate_success"] and not r["primary_success"])
        regressed = sum(1 for r in scored if r["primary_success"] and not r["candidate_success"])
        out["task_success"] = {
            "n": len(scored), "primary": round(sum(r["primary_success"] for r in scored) / len(scored), 4),
            "candidate": round(sum(r["candidate_success"] for r in scored) / len(scored), 4),
            "improved": improved, "regressed": regressed,
            "mcnemar_p": round(binom_two_sided(improved, improved + regressed), 4),
            "regressed_cases": [r["unit_id"] for r in scored if r["primary_success"] and not r["candidate_success"]],
            "improved_cases": [r["unit_id"] for r in scored if r["candidate_success"] and not r["primary_success"]],
        }
    return out


def divergences_md(title: str, rows: list[dict[str, Any]]) -> str:
    lines = [f"# Shadow divergences: {title}", "",
             "Every turn where the candidate's outcome differs from the primary's. Read the candidate reply and "
             "decide whether it is better, worse or equivalent before promoting the candidate.", ""]
    for r in rows:
        for i, t in enumerate(r["turns"], start=1):
            if t["outcome_match"]:
                continue
            p, c = t["primary"], t["candidate"]
            lines += [f"## {r['unit_id']} turn {i} ({r['scenario']})", "",
                      f"- primary: `{p.get('outcome')}` / `{p.get('intent')}`"
                      + (f" (trace `{p['correlation_id']}`)" if p.get("correlation_id") else ""),
                      f"- candidate: `{c['outcome']}` / `{c['intent']}`"
                      + (f", would ask approval for {c['would_request_approval']}" if c["would_request_approval"] else ""),
                      "", "> " + c["response"].replace("\n", "\n> "), ""]
    return "\n".join(lines)


def _git_sha() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main() -> None:
    settings = get_settings()
    p = argparse.ArgumentParser()
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--sim-run", help="simulator/runs/<run_id>: replay its customer messages")
    src.add_argument("--primary-run", help="evals/results/<run_id>: replay its cases")
    p.add_argument("--model", default=settings.active_model)
    p.add_argument("--prompt-version", default="v4")
    p.add_argument("--architecture", choices=["single", "two_role"], default="single")
    p.add_argument("--phases", nargs="+", default=["baseline", "recovery"])
    p.add_argument("--include-faulted", action="store_true", help="also replay sessions that had injected faults")
    p.add_argument("--limit", type=int)
    p.add_argument("--no-reseed", action="store_true")
    args = p.parse_args()

    from app.database.db import ensure_runtime_role, init_schema

    init_schema()
    ensure_runtime_role()
    if args.sim_run:
        source = Path(args.sim_run)
        units = from_simulator(source, set(args.phases), args.limit, not args.include_faulted)
        primary = json.loads((source / "config.json").read_text(encoding="utf-8")).get("app", {})
        primary_label = f"{primary.get('model')}_{primary.get('prompt_version')}_sim"
    else:
        source = Path(args.primary_run)
        units, primary = from_eval_run(source, args.limit)
        primary_label = f"{primary['model']}_{primary['prompt_version']}_{primary['split']}"
    arch = "" if args.architecture == "single" else f"_{args.architecture}"
    cand_label = f"{args.model}_{args.prompt_version}{arch}"
    out = ROOT / "evals" / "results" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_shadow_{cand_label}_vs_{primary_label}"
    out.mkdir(parents=True)
    config = {"source": str(source.relative_to(ROOT)) if source.is_absolute() else str(source),
              "candidate": {"model": args.model, "prompt_version": args.prompt_version, "architecture": args.architecture},
              "primary": primary, "phases": args.phases if args.sim_run else None,
              "include_faulted": args.include_faulted, "units": [u["unit_id"] for u in units],
              "reseed_each_unit": not args.no_reseed, "git_sha": _git_sha(),
              "started_at": datetime.now(timezone.utc).isoformat()}
    (out / "config.json").write_text(json.dumps(config, indent=2, default=str), encoding="utf-8")
    try:
        rows, log = run_units(units, model=args.model, prompt_version=args.prompt_version,
                              architecture=args.architecture, reseed=not args.no_reseed)
    except SystemExit:
        shutil.rmtree(out)  # don't leave a bogus run behind
        raise
    with (out / "raw.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")
    summary = {"config": config, **summarize(rows, log)}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    (out / "divergences.md").write_text(divergences_md(f"{cand_label} vs {primary_label}", rows), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "config"}, indent=2, default=str))
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
