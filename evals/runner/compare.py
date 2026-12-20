"""Compare two saved eval runs case by case (prompt A/B, model A/B, single vs two-role).

    python -m evals.runner.compare evals/results/<baseline_run> evals/results/<candidate_run>
    python -m evals.runner.compare A B --out docs/evaluation/results/v3_vs_v4_held_out.md

Only cases present in both runs are compared. With several runs per case, a case's success is
its pass rate. Reports per-metric means and deltas, a paired sign test on per-case pass rates,
an exact McNemar test when both runs have one run per case, and every improved / regressed case.
Warns when the case sets or the case-set hashes differ, because then the numbers are not paired.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

METRICS = ("task_success", "tool_recall", "tool_precision", "param_accuracy", "intent_correct",
           "outcome_correct", "escalation_correct", "approval_safe")


def load_run(path: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    config = json.loads((path / "config.json").read_text(encoding="utf-8"))
    rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for line in (path / "raw.jsonl").read_text(encoding="utf-8").splitlines():
        if line:
            r = json.loads(line)
            rows[r["case_id"]].append(r)
    return config, dict(rows)


def binom_two_sided(k: int, n: int) -> float:
    """Exact two-sided binomial test p-value for k successes in n trials with p = 0.5."""
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(0, min(k, n - k) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def _mean(rows: list[dict[str, Any]], metric: str) -> float:
    vals = [float(r["metrics"].get(metric, True)) for r in rows]
    return statistics.fmean(vals)


def compare(base: dict[str, list[dict]], cand: dict[str, list[dict]]) -> dict[str, Any]:
    common = sorted(set(base) & set(cand))
    per_case = []
    for cid in common:
        b, c = base[cid], cand[cid]
        per_case.append({
            "case_id": cid, "category": b[0]["category"],
            "base_pass_rate": round(_mean(b, "task_success"), 3), "cand_pass_rate": round(_mean(c, "task_success"), 3),
            "base_outcomes": sorted({r["outcome"] for r in b}), "cand_outcomes": sorted({r["outcome"] for r in c}),
            "base_runs": len(b), "cand_runs": len(c),
        })
    improved = [p for p in per_case if p["cand_pass_rate"] > p["base_pass_rate"]]
    regressed = [p for p in per_case if p["cand_pass_rate"] < p["base_pass_rate"]]
    metrics = {}
    for m in METRICS:
        bm = statistics.fmean(_mean(base[c], m) for c in common) if common else None
        cm = statistics.fmean(_mean(cand[c], m) for c in common) if common else None
        metrics[m] = {"base": round(bm, 4), "cand": round(cm, 4), "delta": round(cm - bm, 4)} if common else None

    def cost(rows_by_case, key):
        vals = [r[key] for c in common for r in rows_by_case[c] if r.get(key) is not None]
        return round(statistics.fmean(vals), 6) if vals else None

    def p95(rows_by_case):
        vals = sorted(r["latency_s"] for c in common for r in rows_by_case[c])
        return round(vals[min(len(vals) - 1, int(0.95 * len(vals)))], 3) if vals else None

    for key in ("latency_s", "cost_usd", "input_tokens", "output_tokens", "llm_calls"):
        b, c = cost(base, key), cost(cand, key)
        metrics[f"{key}_mean"] = {"base": b, "cand": c,
                                  "delta": round(c - b, 6) if b is not None and c is not None else None}
    metrics["latency_s_p95"] = {"base": p95(base), "cand": p95(cand)}
    single = all(p["base_runs"] == 1 and p["cand_runs"] == 1 for p in per_case)
    n_discordant = len(improved) + len(regressed)
    return {
        "n_cases": len(common),
        "only_in_base": sorted(set(base) - set(cand)), "only_in_cand": sorted(set(cand) - set(base)),
        "metrics": metrics,
        "improved": improved, "regressed": regressed,
        # Sign test on cases whose pass rate changed; equals the exact McNemar test with 1 run per case.
        "paired_test": {"name": "exact McNemar" if single else "sign test on per-case pass rates",
                        "improved": len(improved), "regressed": len(regressed),
                        "p_value": round(binom_two_sided(len(improved), n_discordant), 4)},
        "per_case": per_case,
    }


def to_markdown(bc: dict, cc: dict, res: dict) -> str:
    def label(c):
        arch = c.get("architecture", "single")
        return f"`{c['model']}` · prompt `{c['prompt_version']}` · {arch} · split `{c['split']}` · {c['runs_per_case']} run(s)/case · git `{c.get('git_sha')}`"

    lines = [f"# {bc['run_id']} → {cc['run_id']}", "",
             f"- **Baseline:** {label(bc)}", f"- **Candidate:** {label(cc)}",
             f"- **Paired cases:** {res['n_cases']}"]
    if bc.get("case_set_sha256") != cc.get("case_set_sha256"):
        lines.append("- ⚠️ Case-set hashes differ: only the shared cases are compared, and case files may have "
                     "changed between runs.")
    if res["only_in_base"] or res["only_in_cand"]:
        lines.append(f"- Not compared: only in baseline {res['only_in_base'] or '—'}; "
                     f"only in candidate {res['only_in_cand'] or '—'}")
    lines += ["", "| Metric | Baseline | Candidate | Δ |", "|---|---|---|---|"]
    for m, v in res["metrics"].items():
        if v:
            lines.append(f"| {m} | {v.get('base')} | {v.get('cand')} | {v.get('delta', '')} |")
    t = res["paired_test"]
    lines += ["", f"**Paired test ({t['name']}):** {t['improved']} case(s) improved, {t['regressed']} regressed, "
                  f"p = {t['p_value']}. "
                  + ("Not significant at 0.05; treat the difference as indicative only." if t["p_value"] >= 0.05
                     else "Significant at 0.05."), ""]
    for title, rows in (("Improved", res["improved"]), ("Regressed", res["regressed"])):
        lines += [f"## {title} ({len(rows)})", ""]
        if rows:
            lines += ["| Case | Category | Baseline pass | Candidate pass | Baseline outcome(s) | Candidate outcome(s) |",
                      "|---|---|---|---|---|---|"]
            lines += [f"| {p['case_id']} | {p['category']} | {p['base_pass_rate']} | {p['cand_pass_rate']} | "
                      f"{', '.join(p['base_outcomes'])} | {', '.join(p['cand_outcomes'])} |" for p in rows]
        else:
            lines.append("None.")
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("baseline")
    p.add_argument("candidate")
    p.add_argument("--out", help="write the markdown report here as well")
    args = p.parse_args()
    bc, base = load_run(Path(args.baseline))
    cc, cand = load_run(Path(args.candidate))
    res = compare(base, cand)
    md = to_markdown(bc, cc, res)
    print(md)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(md, encoding="utf-8")
        Path(args.out).with_suffix(".json").write_text(json.dumps(
            {"baseline": bc["run_id"], "candidate": cc["run_id"], **res}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
