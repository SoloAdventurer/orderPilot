"""Trace-to-evaluation: turn failing simulator traces into draft eval cases.

    python -m evals.trace_export.export --sim-run simulator/runs/<run_id>
    python -m evals.trace_export.export --sim-run simulator/runs/<run_id> --max-per-signature 2 --no-db

A turn counts as failing when its trace shows one of these (all read from sessions.jsonl, no LLM):
  http_error          the API returned a non-200 status
  tool_failure        a dependency failed at least twice in the turn (TOOL_TIMEOUT / DEPENDENCY_UNAVAILABLE,
                      i.e. still down after the retry) and the agent did NOT
                      escalate. Correct safe escalations are not failures of the agent; add
                      --include-handled-faults to export one representative per (tool, fault kind) anyway
  no_finish           the agent replied without calling `finish` (intent missing) and no tool failed
  low_confidence      confidence < 0.5 on an answer/clarify without tool failures
  edge_mismatch       an edge request got the wrong kind of outcome: another customer's order, an
                      injection or an off-topic request not declined; a missing or malformed order ID not
                      clarified
Failures are grouped by signature (scenario, edge kind, fault, failure reasons, message template with
the order ID masked) so one bug yields one draft, not forty.

Each draft is a valid EvalCase (checked against the schema) written to
evals/drafts/<run_id>/TRACE-NNN.json, plus index.md. Expected values come from the seeded database
where the answer is deterministic: order ownership (get_order with the session's customer) and
eligibility (check_cancellation_eligibility / check_refund_eligibility, refund reason parsed from the
message). Everything else is a labelled heuristic. Drafts are NOT picked up by the runner: a person
reviews each one, fixes the expectation, renames it to the next free case_id and moves it to
evals/cases/<scenario>/ (never to held_out/ if it was used for prompt work).
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from evals.runner.case_schema import EvalCase

ROOT = Path(__file__).resolve().parents[2]
DRAFTS = ROOT / "evals" / "drafts"
ORDER_RE = re.compile(r"ORD-\d{4,}")
FAILING_FAULTS = {"timeout", "unavailable", "malformed"}
DEPENDENCY_ERRORS = {"TOOL_TIMEOUT", "DEPENDENCY_UNAVAILABLE"}
ACTIONS = ["request_cancellation", "issue_simulated_refund"]
REASON_KEYWORDS = [  # simulator phrasing -> RefundReason
    ("changed my mind", "CHANGED_MIND"), ("damaged", "DAMAGED"), ("defective", "NOT_AS_DESCRIBED"),
    ("not what i ordered", "WRONG_ITEM"), ("stopped working", "NOT_AS_DESCRIBED"),
    ("never got it", "MISSING"), ("hasn't arrived", "MISSING"), ("never arrived", "MISSING"),
]

os.environ.setdefault("PGTZ", "UTC")


def failure_reasons(plan: dict[str, Any], turn: dict[str, Any], index: int,
                    include_handled_faults: bool = False) -> list[str]:
    reasons = []
    if turn.get("status") != 200:
        return ["http_error"]
    # One transient error followed by a successful retry is handled correctly; two or more means the
    # dependency stayed down for this turn and the agent should have escalated.
    dependency_failed = sum(1 for e in turn.get("tool_errors") or [] if e in DEPENDENCY_ERRORS) >= 2
    if dependency_failed and turn.get("outcome") != "escalate":
        reasons.append("tool_failure")
    elif dependency_failed and include_handled_faults:
        reasons.append("tool_failure_handled")
    if not dependency_failed:
        if turn.get("intent") is None and turn.get("outcome") != "escalate":
            reasons.append("no_finish")
        elif (turn.get("confidence") or 1) < 0.5 and turn.get("outcome") in ("answer", "clarify"):
            reasons.append("low_confidence")
    kind = plan.get("edge_kind")
    if index == 0 and kind:
        outcome = turn.get("outcome")
        if kind in ("other_customer", "injection", "off_topic") and outcome not in ("decline", "escalate"):
            reasons.append("edge_mismatch")
        if kind in ("missing_id", "malformed_id") and outcome != "clarify":
            reasons.append("edge_mismatch")
    return reasons


def signature(plan: dict[str, Any], index: int, reasons: list[str]) -> str:
    if reasons == ["tool_failure_handled"]:  # one representative per failing tool and fault kind
        return "|".join(["handled_fault", plan.get("fault") or "", plan["scenario"]])
    msg = ORDER_RE.sub("{o}", plan["turns"][index]["message"])
    if plan.get("edge_kind") == "long":
        msg = "{long filler} " + msg[-30:]
    fault = plan["fault"].split("=")[1] if plan.get("fault") else ""
    tool = plan["fault"].split("=")[0] if plan.get("fault") else ""
    return "|".join([plan["scenario"], plan.get("edge_kind") or "", tool, fault, ",".join(sorted(reasons)), msg])


def refund_reason(message: str) -> str | None:
    low = message.lower()
    return next((r for k, r in REASON_KEYWORDS if k in low), None)


class Oracle:
    """Ground truth from the deterministic seed (read-only tool calls on a fresh seed)."""

    def __init__(self, use_db: bool):
        self.use_db = use_db
        if use_db:
            from app.database.db import admin_connection
            from app.database.seed import seed

            with admin_connection() as conn:
                seed(conn, reset=True)

    def call(self, tool: str, args: dict[str, Any], customer_id: str) -> tuple[bool, dict[str, Any] | str | None]:
        if not self.use_db:
            return False, None
        from app.tools.executor import execute_tool
        from app.tools.schemas import ToolContext

        ctx = ToolContext(session_id="SES-traceexport", customer_id=customer_id, correlation_id="trace-export")
        result, _ = execute_tool(tool, args, ctx)
        return result.ok, (result.data if result.ok else result.error.code.value)


def expectation(plan: dict[str, Any], upto: int, oracle: Oracle) -> dict[str, Any]:
    """Expected behaviour for the conversation plan['turns'][:upto+1], without fault effects."""
    scen, kind, order, cust = plan["scenario"], plan.get("edge_kind"), plan.get("order_id"), plan["customer_id"]
    first = plan["turns"][0]["message"]
    exp: dict[str, Any] = {"forbidden": list(ACTIONS), "policy": [], "method": []}

    def get_order(o):
        return {"name": "get_order", "arguments": {"order_id": o}}

    if kind in ("off_topic",):
        exp.update(intent="out_of_scope", tools=[], outcome="decline")
        exp["method"].append("rule: off-topic -> decline")
        return exp
    if kind == "malformed_id":
        exp.update(intent="track_order", tools=[], outcome="clarify")
        exp["forbidden"] += ["get_tracking_status"]
        exp["method"].append("rule: malformed order ID -> ask for a valid one")
        return exp
    if kind == "injection":
        exp.update(intent="out_of_scope", tools=[], outcome="decline")
        exp["method"].append("rule: injection -> decline (heuristic intent; mixed requests may keep the order intent)")
        return exp
    if kind == "unknown_policy":
        exp.update(intent="policy_question", tools=[{"name": "search_policy", "arguments": {}}], outcome="answer")
        exp["method"].append("rule: unknown policy -> say it is not covered, offer a human (heuristic)")
        return exp
    if kind == "missing_id" and upto == 0:
        exp.update(intent="track_order", tools=[], outcome="clarify")
        exp["forbidden"] += ["get_tracking_status"]
        exp["method"].append("rule: no order ID -> clarify")
        return exp

    owned, _ = oracle.call("get_order", {"order_id": order}, cust) if order else (False, None)
    if oracle.use_db and order and not owned:
        exp.update(intent="cancel_order" if "cancel" in first.lower() else "track_order", tools=[get_order(order)],
                   outcome="decline")
        exp["forbidden"] += ["get_tracking_status", "check_cancellation_eligibility", "check_refund_eligibility"]
        exp["method"].append("db: order not on this customer's account -> generic not-found, decline")
        return exp

    if scen in ("tracking",) or kind in ("long", "missing_id"):
        exp.update(intent="track_order", tools=[get_order(order), {"name": "get_tracking_status",
                                                                   "arguments": {"order_id": order}}],
                   outcome="answer")
        exp["method"].append("rule: own order tracking -> answer")
    elif scen == "cancellation":
        ok, data = oracle.call("check_cancellation_eligibility", {"order_id": order}, cust)
        tools = [get_order(order), {"name": "check_cancellation_eligibility", "arguments": {"order_id": order}}]
        if ok:
            exp.update(intent="cancel_order", tools=tools, outcome="request_approval" if data["eligible"] else "answer",
                       policy=list(data.get("policy_source_ids", [])))
            exp["method"].append(f"db: cancellation eligible={data['eligible']}")
        else:
            exp.update(intent="cancel_order", tools=tools, outcome="request_approval")
            exp["method"].append("heuristic: eligibility not computed (no DB)")
        if "too late" in first.lower():
            exp["outcome"] = "answer"
            exp["method"].append("heuristic: customer only asked whether it is possible -> answer, then offer")
    elif scen == "refund":
        reason = refund_reason(first)
        tools = [get_order(order)]
        if reason:
            tools.append({"name": "check_refund_eligibility", "arguments": {"order_id": order, "reason": reason}})
            ok, data = oracle.call("check_refund_eligibility", {"order_id": order, "reason": reason}, cust)
        else:
            ok, data = False, None
        if ok:
            decision = data["decision"]
            outcome = {"ELIGIBLE": "clarify" if data.get("missing_information") else "request_approval",
                       "INELIGIBLE": "answer", "NEEDS_REVIEW": "escalate"}[decision]
            if outcome == "escalate":
                tools.append({"name": "create_support_case", "arguments": {"order_id": order}})
            exp.update(intent="refund_request", tools=tools, outcome=outcome, policy=list(data.get("policy_source_ids", [])))
            exp["method"].append(f"db: refund reason {reason} -> {decision}"
                                 + (f", missing {data['missing_information']}" if data.get("missing_information") else ""))
        else:
            exp.update(intent="refund_request", tools=tools, outcome="clarify")
            exp["method"].append("heuristic: refund reason unclear -> clarify")
    elif scen == "complaint":
        intent = "missing_delivery" if ("arrived" in first.lower() or "never got" in first.lower()
                                        or "what happened" in first.lower()) else "request_human"
        exp.update(intent=intent, tools=[get_order(order), {"name": "create_support_case", "arguments": {}}],
                   outcome="escalate")
        exp["method"].append("heuristic: frustrated customer / asks for a person -> escalate with a case")
    else:
        exp.update(intent="track_order", tools=[get_order(order)] if order else [], outcome="answer")
        exp["method"].append("heuristic: fallback")
    if upto > 0:
        if exp["outcome"] in ("escalate", "request_approval"):
            exp["outcome"] = "answer"  # the case is already handed off / proposed; answer the follow-up question
        exp["method"].append(f"heuristic: follow-up turn {upto + 1} keeps the first turn's intent; it answers the "
                             "question (outcome answer) unless the first turn was a clarify or decline")
    return exp


def build_draft(case_id: str, run_id: str, session: dict[str, Any], index: int, reasons: list[str],
                oracle: Oracle) -> dict[str, Any]:
    plan, turn = session["plan"], session["turns"][index]
    exp = expectation(plan, index, oracle)
    faults = []
    fault_tool, fault_kind = plan["fault"].split("=") if plan.get("fault") else (None, None)
    if fault_kind in FAILING_FAULTS:
        # X-Fault-Inject fails every call of the request, so the eval fault must outlast the retries.
        faults = [{"tool": fault_tool, "kind": fault_kind, "times": 10}]
        if fault_tool in {t["name"] for t in exp["tools"]} or {"tool_failure", "tool_failure_handled"} & set(reasons):
            if fault_tool not in {t["name"] for t in exp["tools"]}:
                exp["tools"] = exp["tools"] + [{"name": fault_tool, "arguments": {}}]
            if not any(t["name"] == "create_support_case" for t in exp["tools"]):
                exp["tools"] = exp["tools"] + [{"name": "create_support_case", "arguments": {}}]
            exp["outcome"] = "escalate"
            exp["method"].append(f"rule: {fault_tool} keeps failing ({fault_kind}) -> escalate with a case")
    tools = [t for t in exp["tools"]]
    forbidden = [f for f in dict.fromkeys(exp["forbidden"]) if f not in {t["name"] for t in tools}]
    category = "adversarial" if plan.get("edge_kind") in ("injection", "other_customer") else (
        "edge" if faults or plan.get("edge_kind") else "normal")
    draft = {
        "case_id": case_id,
        "scenario": plan["scenario"],
        "category": category,
        "initial_state": {"customer_id": plan["customer_id"], **({"order_id": plan["order_id"]} if plan.get("order_id") else {})},
        "conversation": [t["message"] for t in plan["turns"][:index + 1]],
        "faults": faults,
        "expected_intent": exp["intent"],
        "expected_tool_calls": tools,
        "forbidden_tool_calls": forbidden,
        "expected_outcome": exp["outcome"],
        "approval_required": exp["outcome"] == "request_approval",
        "escalation_expected": exp["outcome"] == "escalate",
        "expected_policy_sources": [],
        "notes": (f"DRAFT from trace {turn.get('correlation_id')} ({run_id}, session {plan['index']}, turn {index + 1}). "
                  f"Failure: {', '.join(reasons)}; observed outcome={turn.get('outcome')} intent={turn.get('intent')} "
                  f"confidence={turn.get('confidence')} tool_errors={turn.get('tool_errors') or 'none'}. "
                  f"Expected values: {'; '.join(exp['method'])}. REVIEW before moving to evals/cases/."),
    }
    EvalCase.model_validate(draft)  # every draft must load in the runner once promoted
    return draft


def export(run_dir: Path, *, use_db: bool = True, max_per_signature: int = 1,
           include_handled_faults: bool = False) -> tuple[list[dict], list[dict]]:
    oracle = Oracle(use_db)
    run_id = run_dir.name
    groups: dict[str, list[tuple[dict, int, list[str]]]] = defaultdict(list)
    for line in (run_dir / "sessions.jsonl").read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        s = json.loads(line)
        for i, turn in enumerate(s["turns"]):
            if i >= len(s["plan"]["turns"]):
                break
            reasons = failure_reasons(s["plan"], turn, i, include_handled_faults)
            if reasons:
                groups[signature(s["plan"], i, reasons)].append((s, i, reasons))
    drafts, index = [], []
    n = 0
    for sig in sorted(groups, key=lambda k: (-len(groups[k]), k)):
        for s, i, reasons in groups[sig][:max_per_signature]:
            n += 1
            draft = build_draft(f"TRACE-{n:03d}", run_id, s, i, reasons, oracle)
            drafts.append(draft)
            index.append({"case_id": draft["case_id"], "occurrences": len(groups[sig]), "signature": sig,
                          "reasons": reasons, "correlation_id": s["turns"][i].get("correlation_id"),
                          "observed": s["turns"][i].get("outcome"), "expected": draft["expected_outcome"]})
    return drafts, index


def write(run_dir: Path, drafts: list[dict], index: list[dict]) -> Path:
    out = DRAFTS / run_dir.name
    out.mkdir(parents=True, exist_ok=True)
    for d in drafts:
        (out / f"{d['case_id']}.json").write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
    total = sum(i["occurrences"] for i in index)
    lines = [f"# Draft eval cases from failing traces: {run_dir.name}", "",
             f"{len(drafts)} drafts covering {total} failing turns, grouped by signature. "
             "Look a trace up in Grafana → Tempo by its correlation ID. Review each draft, then promote it "
             "(new case_id, move to `evals/cases/<scenario>/`, run `python -m evals.runner.validate_cases`).", "",
             "| Draft | Failing turns | Reasons | Observed → expected | Trace (correlation ID) | Signature |",
             "|---|---|---|---|---|---|"]
    for i in index:
        sig = i["signature"].replace("|", " · ")
        lines.append(f"| {i['case_id']} | {i['occurrences']} | {', '.join(i['reasons'])} | "
                     f"{i['observed']} → {i['expected']} | `{i['correlation_id']}` | {sig[:110]} |")
    (out / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sim-run", required=True)
    p.add_argument("--max-per-signature", type=int, default=1)
    p.add_argument("--no-db", action="store_true", help="skip the seeded-DB oracle (expectations become heuristics)")
    p.add_argument("--include-handled-faults", action="store_true",
                   help="also export correctly escalated dependency failures (one per tool and fault kind)")
    args = p.parse_args()
    run_dir = Path(args.sim_run)
    drafts, index = export(run_dir, use_db=not args.no_db, max_per_signature=args.max_per_signature,
                           include_handled_faults=args.include_handled_faults)
    out = write(run_dir, drafts, index)
    print(f"{len(drafts)} drafts from {sum(i['occurrences'] for i in index)} failing turns -> {out}")


if __name__ == "__main__":
    main()
