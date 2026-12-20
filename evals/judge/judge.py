"""LLM judge: label the human-evaluation sample with the same definitions the raters use.

    python -m evals.judge.judge --model claude-sonnet-5-5          # needs ANTHROPIC_API_KEY
    python -m evals.judge.judge --model deepseek-v4-pro            # needs DEEPSEEK_API_KEY

Writes evals/human_eval/labels/llm_judge_<model>.csv (same columns as the rater sheets, the
rationale goes in `comment`) and a raw JSONL with token usage next to it. The judge sees exactly
what the raters see in packet.md: no model name, prompt version or automatic score.
Use a different model from the one that produced the replies where possible (self-preference bias).
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from app.agent.llm import LLM, LLMError, make_llm
from evals.runner.validate_cases import ROOT

HUMAN_EVAL = ROOT / "human_eval"
PROMPT = Path(__file__).with_name("prompt.md")
LABELS = {"resolution": ("correct", "incorrect"), "grounded": ("yes", "no")}
LABEL_TOOL = {
    "name": "label",
    "description": "Record your labels for this item. Call exactly once.",
    "input_schema": {
        "type": "object",
        "properties": {
            "resolution": {"type": "string", "enum": list(LABELS["resolution"])},
            "grounded": {"type": "string", "enum": list(LABELS["grounded"])},
            "rationale": {"type": "string"},
        },
        "required": ["resolution", "grounded", "rationale"],
        "additionalProperties": False,
    },
}


def item_text(item: dict[str, Any]) -> str:
    """The blind view of an item (no `key`)."""
    agent = item["agent"]
    parts = [
        f"Signed-in customer: {item['customer_id']}",
        "Customer message(s):\n" + "\n".join(f"<<< {m} >>>" for m in item["conversation"]),
        f"Reference note from the test author: {item.get('reference_note') or '(none)'}",
        "Tool results:\n" + json.dumps(item["tool_results"], indent=1, default=str),
        f"Assistant outcome: {agent['outcome']} | intent: {agent['intent']} | "
        f"cited sources: {', '.join(agent.get('policy_sources') or []) or 'none'}",
    ]
    if agent.get("pending_action"):
        pa = agent["pending_action"]
        parts.append(f"Proposed action awaiting the customer's approval: {pa.get('tool')} {pa.get('arguments')}")
    parts.append("Assistant reply:\n<<<\n" + agent["response"] + "\n>>>")
    return "\n\n".join(parts)


def judge_item(llm: LLM, system: str, item: dict[str, Any]) -> dict[str, Any]:
    try:
        resp = llm.complete(system, [{"role": "user", "content": item_text(item)}], [LABEL_TOOL])
    except LLMError as exc:
        return {"item_id": item["item_id"], "resolution": "", "grounded": "", "comment": f"judge error: {exc.kind}"}
    calls = [c for c in resp.tool_calls if c["name"] == "label"]
    raw = calls[-1]["input"] if calls else {}
    out = {"item_id": item["item_id"],
           "resolution": raw.get("resolution") if raw.get("resolution") in LABELS["resolution"] else "",
           "grounded": raw.get("grounded") if raw.get("grounded") in LABELS["grounded"] else "",
           "comment": str(raw.get("rationale", "no label call" if not calls else ""))[:300].replace("\n", " "),
           "input_tokens": resp.input_tokens, "output_tokens": resp.output_tokens}
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="claude-sonnet-5-5")
    p.add_argument("--sample", default=str(HUMAN_EVAL / "sample_v1.jsonl"))
    p.add_argument("--effort", default="medium")
    p.add_argument("--tag", default="", help="suffix for the output files, e.g. v2 -> llm_judge_<model>_v2.csv")
    args = p.parse_args()

    items = [json.loads(line) for line in Path(args.sample).read_text(encoding="utf-8").splitlines() if line]
    llm = make_llm(args.model, effort=args.effort)
    system = PROMPT.read_text(encoding="utf-8")
    rows = []
    for item in items:
        row = judge_item(llm, system, item)
        rows.append(row)
        print(f"{row['item_id']}: resolution={row['resolution'] or '?'} grounded={row['grounded'] or '?'}")
    # labels go next to the sample they judge, so a fresh sample's labels never mix with the v1 ones
    labels_dir = Path(args.sample).parent / "labels"
    labels_dir.mkdir(parents=True, exist_ok=True)
    name = f"llm_judge_{args.model}" + (f"_{args.tag}" if args.tag else "")
    out = labels_dir / f"{name}.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["item_id", "resolution", "grounded", "comment"])
        for r in rows:
            w.writerow([r["item_id"], r["resolution"], r["grounded"], r["comment"]])
    (Path(args.sample).parent / f"{name}_raw.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    print(f"saved {out}")


if __name__ == "__main__":
    main()
