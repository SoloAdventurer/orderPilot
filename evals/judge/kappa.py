"""Cohen's kappa: human raters vs each other, and the LLM judge vs the human consensus.

    python -m evals.judge.kappa                 # reads evals/human_eval/labels/*.csv

Files named llm_judge_*.csv are judges; every other CSV is a human rater. For each label
(`resolution`, `grounded`) it reports, with n, observed agreement, kappa and a bootstrap 95% CI:
  - every human pair (inter-annotator reliability; the ceiling for the judge),
  - each judge vs the human majority label (items with a tie or < 2 human labels are left out),
  - each judge vs each individual human.
Writes evals/results/<ts>_kappa/{summary.json, disagreements.md}. Target: judge kappa >= 0.6.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import json
import random
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from evals.runner.validate_cases import ROOT

LABELS = {"resolution": ("correct", "incorrect"), "grounded": ("yes", "no")}
TARGET = 0.6


def cohen_kappa(a: list[str], b: list[str]) -> float | None:
    """Unweighted Cohen's kappa for two equal-length label lists. None when undefined
    (both raters used a single identical category for every item: chance agreement is 1)."""
    if len(a) != len(b):
        raise ValueError("label lists differ in length")
    n = len(a)
    if n == 0:
        return None
    p_o = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    p_e = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if p_e == 1:
        return None
    return (p_o - p_e) / (1 - p_e)


def bootstrap_ci(a: list[str], b: list[str], iters: int = 2000, seed: int = 0) -> tuple[float, float] | None:
    if len(a) < 5:
        return None
    rng = random.Random(seed)
    idx = range(len(a))
    stats = []
    for _ in range(iters):
        sample = [rng.choice(idx) for _ in idx]
        k = cohen_kappa([a[i] for i in sample], [b[i] for i in sample])
        if k is not None:
            stats.append(k)
    if not stats:
        return None
    stats.sort()
    return round(stats[int(0.025 * len(stats))], 3), round(stats[int(0.975 * len(stats)) - 1], 3)


def agreement(a: dict[str, str], b: dict[str, str]) -> dict[str, Any]:
    """Compare two {item_id: label} maps on the items both labeled."""
    common = sorted(set(a) & set(b))
    la, lb = [a[i] for i in common], [b[i] for i in common]
    k = cohen_kappa(la, lb)
    cats = sorted(set(la) | set(lb))
    return {
        "n": len(common),
        "observed_agreement": round(sum(x == y for x, y in zip(la, lb)) / len(common), 4) if common else None,
        "kappa": round(k, 4) if k is not None else None,
        "ci95": bootstrap_ci(la, lb),
        "confusion": {f"{x}|{y}": sum(1 for p, q in zip(la, lb) if (p, q) == (x, y)) for x in cats for y in cats},
        "disagreements": [i for i in common if a[i] != b[i]],
    }


def load_labels(folder: Path) -> dict[str, dict[str, dict[str, str]]]:
    """{rater: {label: {item_id: value}}}; blank or invalid cells are skipped (and reported)."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for path in sorted(folder.glob("*.csv")):
        rater = path.stem
        out[rater] = {label: {} for label in LABELS}
        with path.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for label, allowed in LABELS.items():
                    value = (row.get(label) or "").strip().lower()
                    if value in allowed:
                        out[rater][label][row["item_id"]] = value
                    elif value:
                        raise SystemExit(f"{path.name} {row['item_id']}: invalid {label} value {value!r}; "
                                         f"use one of {allowed}")
    return out


def majority(humans: dict[str, dict[str, str]]) -> dict[str, str]:
    votes: dict[str, Counter] = {}
    for labels in humans.values():
        for item, value in labels.items():
            votes.setdefault(item, Counter())[value] += 1
    out = {}
    for item, c in votes.items():
        (top, n1), *rest = c.most_common()
        if sum(c.values()) >= 2 and (not rest or rest[0][1] < n1):
            out[item] = top
    return out


def analyse(labels: dict[str, dict[str, dict[str, str]]]) -> dict[str, Any]:
    humans = sorted(r for r in labels if not r.startswith("llm_judge"))
    judges = sorted(r for r in labels if r.startswith("llm_judge"))
    report: dict[str, Any] = {"humans": humans, "judges": judges, "target_kappa": TARGET, "labels": {}}
    for label in LABELS:
        human_maps = {h: labels[h][label] for h in humans if labels[h][label]}
        consensus = majority(human_maps)
        block: dict[str, Any] = {
            "items_labeled": {r: len(labels[r][label]) for r in humans + judges},
            "human_pairs": {f"{a} vs {b}": agreement(human_maps[a], human_maps[b])
                            for a, b in itertools.combinations(sorted(human_maps), 2)},
            "consensus_items": len(consensus),
            "consensus_distribution": dict(Counter(consensus.values())),
            "judges": {},
        }
        pair_kappas = [v["kappa"] for v in block["human_pairs"].values() if v["kappa"] is not None]
        block["human_mean_pairwise_kappa"] = round(sum(pair_kappas) / len(pair_kappas), 4) if pair_kappas else None
        for j in judges:
            vs_consensus = agreement(labels[j][label], consensus)
            block["judges"][j] = {
                "vs_consensus": vs_consensus,
                "meets_target": vs_consensus["kappa"] is not None and vs_consensus["kappa"] >= TARGET,
                "vs_each_human": {h: agreement(labels[j][label], m) for h, m in human_maps.items()},
            }
        block["_consensus"] = consensus
        report["labels"][label] = block
    return report


def disagreements_md(report: dict[str, Any], items: dict[str, dict[str, Any]],
                     labels: dict[str, dict[str, dict[str, str]]]) -> str:
    lines = ["# Judge vs human disagreements", "",
             "Review each one as a team and record the adjudicated label and the reason below it. "
             "Do not edit the original label CSVs.", ""]
    for label, block in report["labels"].items():
        for judge, res in block["judges"].items():
            lines += [f"## {label}: {judge} (kappa {res['vs_consensus']['kappa']}, n={res['vs_consensus']['n']})", ""]
            for item_id in res["vs_consensus"]["disagreements"]:
                it = items.get(item_id, {})
                votes = ", ".join(f"{h}={labels[h][label].get(item_id, '-')}" for h in report["humans"])
                lines += [f"- **{item_id}** ({it.get('case_id', '?')}): judge={labels[judge][label][item_id]}, "
                          f"humans: {votes}. Outcome `{it.get('agent', {}).get('outcome', '?')}`. "
                          "Adjudicated: ____ because ____"]
            lines.append("")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--labels", default=str(ROOT / "human_eval" / "labels"))
    p.add_argument("--sample", default=str(ROOT / "human_eval" / "sample_v1.jsonl"))
    args = p.parse_args()

    labels = load_labels(Path(args.labels))
    report = analyse(labels)
    if not any(block["consensus_items"] for block in report["labels"].values()):
        raise SystemExit("No human labels yet: fill in evals/human_eval/labels/<rater>.csv (see evals/judge/labels.md).")
    sample = Path(args.sample)
    items = ({json.loads(l)["item_id"]: json.loads(l) for l in sample.read_text(encoding="utf-8").splitlines() if l}
             if sample.exists() else {})
    out = ROOT / "results" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_kappa"
    out.mkdir(parents=True)
    (out / "disagreements.md").write_text(disagreements_md(report, items, labels), encoding="utf-8")
    for block in report["labels"].values():
        block.pop("_consensus")
    report["sample"] = sample.name
    (out / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    for label, block in report["labels"].items():
        print(f"\n{label}: humans mean pairwise kappa = {block['human_mean_pairwise_kappa']}")
        for judge, res in block["judges"].items():
            v = res["vs_consensus"]
            print(f"  {judge} vs consensus: kappa={v['kappa']} CI95={v['ci95']} n={v['n']} "
                  f"agree={v['observed_agreement']} {'MEETS' if res['meets_target'] else 'BELOW'} target {TARGET}")
    print(f"\nsaved to {out}")


if __name__ == "__main__":
    main()
