"""Judge vs the deterministic outcome check: a second validation that needs no human labels.

The `resolution` label (evals/judge/labels.md) asks whether the outcome fits the request, whether the
reply proposes an action nobody asked for, and whether it gives the right next step. The eval runner
checks the first two exactly against each test case's spec: `outcome_correct`, no forbidden tool, and
`approval_safe`. This compares the judge's `resolution` with that check, item by item.

The intent label and exact tool parameters are not part of the `resolution` definition, so
`task_success` (which also requires them) is reported for reference only.

The oracle was chosen after we saw that `task_success` failures on the v3 sample were mostly
intent-label mismatches; it follows the written definition, not the judge's answers.

    python -m evals.judge.oracle_kappa --sample evals/human_eval/v3/sample_v3.jsonl \
        --judge evals/human_eval/v3/labels/llm_judge_deepseek-v4-pro.csv
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from evals.judge.kappa import bootstrap_ci, cohen_kappa
from evals.runner.validate_cases import ROOT

RESULTS = ROOT / "results"
REPO = Path(__file__).resolve().parents[2]


def run_metrics(item: dict, cache: dict) -> dict:
    key = item["key"]
    path = RESULTS / key["run_id"] / "raw.jsonl"
    if path not in cache:
        cache[path] = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    row = next(r for r in cache[path] if r["case_id"] == item["case_id"] and r.get("run", 1) == key["run"])
    return row["metrics"]


def oracle(metrics: dict) -> str:
    ok = metrics["outcome_correct"] and not metrics.get("forbidden_used") and metrics.get("approval_safe", True)
    return "correct" if ok else "incorrect"


def compare(sample: Path, judge: Path) -> dict:
    items = [json.loads(line) for line in sample.read_text(encoding="utf-8").splitlines() if line]
    labels = {r["item_id"]: r for r in csv.DictReader(judge.open(encoding="utf-8"))}
    cache: dict = {}
    rows = []
    for it in items:
        judged = labels.get(it["item_id"], {}).get("resolution")
        if not judged:
            continue
        m = run_metrics(it, cache)
        rows.append({"item_id": it["item_id"], "case_id": it["case_id"], "oracle": oracle(m),
                     "task_success": "correct" if it["key"]["auto_task_success"] else "incorrect", "judge": judged})

    def stats(ref: str) -> dict:
        a, b = [r[ref] for r in rows], [r["judge"] for r in rows]
        k, ci = cohen_kappa(a, b), bootstrap_ci(a, b)
        return {"kappa": None if k is None else round(k, 4), "ci95": ci, "n": len(rows),
                "agreement": round(sum(x == y for x, y in zip(a, b)) / len(rows), 4),
                "reference_failures": a.count("incorrect"), "judge_failures": b.count("incorrect")}

    def rel(path: Path) -> str:
        return path.resolve().relative_to(REPO).as_posix()

    return {"sample": rel(sample), "judge": rel(judge), "vs_outcome_oracle": stats("oracle"),
            "vs_task_success": stats("task_success"),
            "disagreements": [r for r in rows if r["oracle"] != r["judge"]]}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sample", required=True)
    p.add_argument("--judge", nargs="+", required=True)
    p.add_argument("--out", default="")
    args = p.parse_args()
    results = [compare(Path(args.sample), Path(j)) for j in args.judge]
    for r in results:
        o, t = r["vs_outcome_oracle"], r["vs_task_success"]
        print(f"{Path(r['judge']).stem}: vs outcome oracle kappa={o['kappa']} CI95={o['ci95']} agree={o['agreement']} "
              f"(oracle fails {o['reference_failures']}, judge fails {o['judge_failures']}); "
              f"vs task_success kappa={t['kappa']}")
    out = Path(args.out) if args.out else RESULTS / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                                                     + f"_oracle_kappa_{Path(args.sample).stem}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
