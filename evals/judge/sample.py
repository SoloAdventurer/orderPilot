"""Draw the human-evaluation sample from saved eval runs.

    python -m evals.judge.sample                       # 50 items, seed 13 -> evals/human_eval/
    python -m evals.judge.sample --n 60 --seed 2 --raters ali m1 m2

Writes:
  evals/human_eval/sample_v1.jsonl    every item with full context + a hidden key (run, model, prompt, auto score)
  evals/human_eval/packet.md          blind labeling packet for raters (no model/prompt/auto score)
  evals/human_eval/labels/<rater>.csv one empty label sheet per rater (item_id, resolution, grounded, comment)

Older runs did not save tool outputs, so each item's read-only tool calls are replayed against a
freshly seeded database (deterministic seed + pinned BUSINESS_NOW give the same results the agent
saw). Calls that failed in the run keep their recorded error code. search_policy results are
reconstructed from the cited policy sections. Runs saved after this change carry `evidence` already.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from evals.runner.validate_cases import ROOT, load_cases

# Replayed timestamps must read like the agent saw them (the compose Postgres runs in UTC).
os.environ.setdefault("PGTZ", "UTC")

RESULTS = ROOT / "results"
OUT = ROOT / "human_eval"
# Runs on the current case set and code, plus two earlier ones for a wider spread of failure types.
DEFAULT_RUNS = [
    "20261218T163824Z_deepseek-flash_v3_dev",
    "20261218T100953Z_deepseek-flash_v3_dev",
    "20261217T190354Z_claude-sonnet-5-5_v3_dev",
    "20261217T191033Z_claude-sonnet-5-5_v2_dev",
    "20261217T151838Z_deepseek-v4-pro_v2_dev",
    "20261217T150757Z_claude-sonnet-5-5_v1_dev",
]
READ_TOOLS = {"get_order", "get_tracking_status", "check_cancellation_eligibility", "check_refund_eligibility"}


def load_rows(run_ids: list[str]) -> list[dict[str, Any]]:
    rows = []
    for run_id in run_ids:
        config = json.loads((RESULTS / run_id / "config.json").read_text(encoding="utf-8"))
        for line in (RESULTS / run_id / "raw.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            row["_key"] = {"run_id": run_id, "model": config["model"], "prompt_version": config["prompt_version"],
                           "run": row.get("run", 1), "auto_task_success": row["metrics"]["task_success"]}
            rows.append(row)
    return rows


def stratified_sample(rows: list[dict[str, Any]], n: int, seed: int, fail_share: float = 0.4) -> list[dict[str, Any]]:
    """Over-sample automatic failures (they carry the disagreements worth measuring), spread over
    cases so one case doesn't dominate, and keep the draw reproducible."""
    rng = random.Random(seed)
    fails = [r for r in rows if not r["metrics"]["task_success"]]
    passes = [r for r in rows if r["metrics"]["task_success"]]
    picked: list[dict[str, Any]] = []
    for pool, quota in ((fails, round(n * fail_share)), (passes, n)):
        by_case: dict[str, list] = defaultdict(list)
        for r in pool:
            by_case[r["case_id"]].append(r)
        for items in by_case.values():
            rng.shuffle(items)
        order = sorted(by_case)
        rng.shuffle(order)
        taken = 0
        while taken < quota and len(picked) < n and any(by_case.values()):
            for case_id in order:  # round-robin over cases
                if by_case[case_id] and taken < quota and len(picked) < n:
                    picked.append(by_case[case_id].pop())
                    taken += 1
    rng.shuffle(picked)
    return picked


def _policy_sections() -> dict[str, dict[str, str]]:
    from app.retrieval.policies import chunk_policy, load_policies

    out = {}
    for doc in load_policies():
        for chunk in chunk_policy(doc):
            out[chunk.source_id] = {"section": chunk.section, "text": chunk.text}
    return out


CASE_ID_NOT_RECORDED = "generated when the case was opened; not recorded in this replay"


def reconstruct_tool_results(row: dict[str, Any], customer_id: str, sections: dict[str, dict[str, str]]) -> list[dict]:
    """Replay the run's read-only calls on a fresh seed. Requires Postgres."""
    from app.database.db import admin_connection
    from app.database.seed import seed
    from app.tools.executor import execute_tool
    from app.tools.schemas import ToolContext

    with admin_connection() as conn:
        seed(conn, reset=True)
    ctx = ToolContext(session_id="SES-humaneval", customer_id=customer_id, correlation_id="human-eval-replay")
    out = []
    for call in row["tool_calls"]:
        item = {"tool": call["name"], "arguments": call["arguments"]}
        if not call["ok"]:
            item["error"] = call["error_code"]
        elif call["name"] in READ_TOOLS:
            result, _ = execute_tool(call["name"], call["arguments"], ctx)
            item["result"] = result.data if result.ok else {"error": result.error.code.value}
        elif call["name"] == "search_policy":
            cited = [s for s in row.get("policy_sources", []) if s in sections]
            item["result"] = {"passages_cited_in_reply": [{"source_id": s, **sections[s]} for s in cited]}
        elif call["name"] == "create_support_case":
            # Replaying would open a new case with a new random ID. Use the ID the run recorded (evidence, runs
            # from 2026-12-18 on); older runs did not save it, so say so rather than make the quoted ID look invented.
            refs = [e["ref"] for e in row.get("evidence", []) if e.get("kind") == "case"]
            item["result"] = {"case_opened": True, "case_id": refs[0] if refs else CASE_ID_NOT_RECORDED}
        else:
            item["result"] = {"recorded_ok": True}
        out.append(item)
    return out


def build_items(picked: list[dict[str, Any]], *, replay: bool = True) -> list[dict[str, Any]]:
    cases = {c.case_id: c for split in load_cases().values() for c in split}
    sections = _policy_sections() if replay else {}
    items = []
    for i, row in enumerate(picked, start=1):
        case = cases[row["case_id"]]
        tools = (row["evidence"] if row.get("evidence") else
                 reconstruct_tool_results(row, case.initial_state.customer_id, sections) if replay else
                 [{"tool": c["name"], "arguments": c["arguments"], "error": c["error_code"]} for c in row["tool_calls"]])
        items.append({
            "item_id": f"HE-{i:03d}",
            "case_id": row["case_id"],
            "scenario": case.scenario,
            "customer_id": case.initial_state.customer_id,
            "conversation": case.conversation,
            "reference_note": case.notes,
            "tool_results": tools,
            "agent": {"response": row["response"], "outcome": row["outcome"], "intent": row["intent"],
                      "policy_sources": row.get("policy_sources", []), "pending_action": row.get("pending_action")},
            "key": row["_key"],  # hidden from raters and the judge
        })
    return items


def write_packet(items: list[dict[str, Any]], path: Path, version: str = "v1") -> None:
    labels = (path.parent / "labels").relative_to(ROOT.parent).as_posix()
    lines = [f"# OrderPilot human evaluation packet (sample {version})", "",
             f"{len(items)} items. Label definitions: `evals/judge/labels.md`. Write labels in your own "
             f"`{labels}/<name>.csv`. Model, prompt and automatic scores are hidden on purpose.", ""]
    for it in items:
        lines += [f"## {it['item_id']} ({it['scenario']})", "",
                  f"**Signed-in customer:** {it['customer_id']}", "", "**Customer:**"]
        lines += [f"> {m}" for m in it["conversation"]]
        lines += ["", f"**Reference note from the test author:** {it['reference_note'] or '(none)'}", "",
                  "**Tool results:**", "", "```json", json.dumps(it["tool_results"], indent=1, default=str), "```", "",
                  f"**Agent outcome:** `{it['agent']['outcome']}` · intent `{it['agent']['intent']}` · "
                  f"cited {', '.join(it['agent']['policy_sources']) or 'nothing'}"]
        if it["agent"]["pending_action"]:
            pa = it["agent"]["pending_action"]
            lines.append(f"**Proposed action awaiting approval:** {pa.get('tool')} {pa.get('arguments')}")
        lines += ["", "**Agent reply:**", ""] + [f"> {ln}" if ln else ">" for ln in it["agent"]["response"].splitlines()]
        lines += ["", "resolution: ☐ correct ☐ incorrect   grounded: ☐ yes ☐ no", "", "---", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_sheets(items: list[dict[str, Any]], raters: list[str], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for rater in raters:
        path = folder / f"{rater}.csv"
        if path.exists():
            continue  # never overwrite someone's labels
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["item_id", "resolution", "grounded", "comment"])
            for it in items:
                w.writerow([it["item_id"], "", "", ""])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--runs", nargs="+", default=DEFAULT_RUNS)
    p.add_argument("--n", type=int, default=50)
    p.add_argument("--seed", type=int, default=13)
    p.add_argument("--raters", nargs="+", default=["rater_ali", "rater_m1", "rater_m2"])
    p.add_argument("--no-replay", action="store_true", help="skip DB replay of tool results (no Postgres)")
    p.add_argument("--version", default="v1")
    p.add_argument("--out", default=str(OUT),
                   help="folder for the sample, packet and rating sheets; use a new one for a fresh sample "
                        "(e.g. evals/human_eval/v3) so packet.md and the existing labels are left alone")
    args = p.parse_args()
    out = Path(args.out)
    if out.resolve() == OUT.resolve() and (OUT / "packet.md").exists() and args.version != "v1":
        raise SystemExit("evals/human_eval/ already holds the labelled v1 sample; pass --out evals/human_eval/<version>")

    picked = stratified_sample(load_rows(args.runs), args.n, args.seed)
    items = build_items(picked, replay=not args.no_replay)
    out.mkdir(parents=True, exist_ok=True)
    sample_path = out / f"sample_{args.version}.jsonl"
    sample_path.write_text("".join(json.dumps(it, default=str) + "\n" for it in items), encoding="utf-8")
    write_packet(items, out.resolve() / "packet.md", args.version)
    write_sheets(items, args.raters, out / "labels")
    fails = sum(1 for it in items if not it["key"]["auto_task_success"])
    print(f"{len(items)} items ({fails} automatic failures, {len({it['case_id'] for it in items})} cases) "
          f"-> {sample_path}")


if __name__ == "__main__":
    main()
