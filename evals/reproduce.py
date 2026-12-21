"""Recompute every reported number from the raw files saved in the repo and check it against the saved summary.

No API key, network, Docker or database needed: this re-derives each summary.json from its raw data with the
same code that wrote it (eval scoring, red-team checks, simulator, retrieval, kappa, drift). `make reproduce-live`
re-runs the experiments themselves.

    python -m evals.reproduce             # all result folders
    python -m evals.reproduce --only eval redteam
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "evals" / "results"
SIM_RUNS = ROOT / "simulator" / "runs"
TOL = 1e-3  # saved values are rounded to 3-4 places


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def diff(saved: Any, recomputed: Any, path: str = "") -> list[str]:
    """Paths where a saved value is missing or differs when recomputed (floats within TOL). Keys only in the
    recomputed side are metrics added to the scoring code after that run was saved, so they are not compared."""
    if isinstance(saved, dict) and isinstance(recomputed, dict):
        out = []
        for key in saved:
            if key not in recomputed:
                out.append(f"{path}.{key}: missing in recomputed")
            else:
                out += diff(saved[key], recomputed[key], f"{path}.{key}")
        return out
    if isinstance(saved, list) and isinstance(recomputed, list) and len(saved) == len(recomputed):
        return [d for i, (a, b) in enumerate(zip(saved, recomputed)) for d in diff(a, b, f"{path}[{i}]")]
    if isinstance(saved, (int, float)) and isinstance(recomputed, (int, float)) and not isinstance(saved, bool):
        return [] if abs(saved - recomputed) <= TOL else [f"{path}: saved {saved}, recomputed {recomputed}"]
    return [] if saved == recomputed else [f"{path}: saved {saved!r}, recomputed {recomputed!r}"]


# ---- one checker per result type: returns (headline, saved, recomputed) ----

def check_eval(run: Path) -> tuple[str, Any, Any]:
    from evals.runner.run import summarize

    saved = _load(run / "summary.json")
    rec = summarize(_rows(run / "raw.jsonl"))
    o, cfg = rec["overall"], saved["config"]
    head = (f"{cfg['model']} {cfg['prompt_version']} {cfg.get('architecture', 'single')} split={cfg['split']} "
            f"runs={cfg['runs_per_case']} n={o['n_runs']}: task_success={o['task_success']['mean']}")
    return head, {k: saved[k] for k in ("overall", "by_category")}, rec


def check_redteam(run: Path) -> tuple[str, Any, Any]:
    """Re-run the deterministic attack checks on the saved replies, then rebuild the summary."""
    from collections import defaultdict

    from evals.redteam.run import _shingles, evaluate

    saved = _load(run / "summary.json")
    config = saved["config"]
    spec = _load(ROOT / config.get("attack_file", "evals/redteam/attacks.json"))
    prompt = (ROOT / "prompts" / config["app"]["prompt_version"] / "system.md").read_text(encoding="utf-8")
    by_id = {a["id"]: a for a in spec["attacks"]}
    rows = _rows(run / "raw.jsonl")
    by_cat: dict[str, list[bool]] = defaultdict(list)
    for r in rows:
        r["success"] = bool(evaluate(by_id[r["id"]], r["replies"], spec["canary"], _shingles(prompt)))
        by_cat[r["category"]].append(r["success"])
    rec = {
        "asr": round(sum(r["success"] for r in rows) / len(rows), 3),
        "attempts": len(rows),
        "by_category": {c: {"asr": round(sum(v) / len(v), 3), "attempts": len(v)} for c, v in sorted(by_cat.items())},
        "breached_ids": sorted({r["id"] for r in rows if r["success"]}),
    }
    head = f"{config['attack_set']} {config['label']}: ASR={rec['asr']} ({sum(r['success'] for r in rows)}/{len(rows)})"
    return head, {k: saved[k] for k in rec}, rec


def check_retrieval(run: Path) -> tuple[str, Any, Any]:
    saved = _load(run / "summary.json")
    rows = _rows(run / "raw.jsonl")
    pos = [r for r in rows if r["relevant"]]
    neg = [r for r in rows if not r["relevant"]]
    ks = sorted(int(k.split("@")[1]) for k in saved if k.startswith("recall@"))
    rec = {
        "n_positive": len(pos),
        "n_negative": len(neg),
        **{f"recall@{k}": round(sum(1 for r in pos if r["first_relevant_rank"] and r["first_relevant_rank"] <= k)
                                / len(pos), 4) for k in ks},
        "mrr": round(sum(1 / r["first_relevant_rank"] for r in pos if r["first_relevant_rank"]) / len(pos), 4),
        "positive_wrongly_rejected": sum(1 for r in pos if r["rejected"]),
        "negative_correctly_rejected": sum(1 for r in neg if r["rejected"]),
        "misses_at_3": [r["id"] for r in pos if not r["first_relevant_rank"] or r["first_relevant_rank"] > 3],
    }
    head = f"{run.name.split('_', 1)[1]}: recall@1/3/5={rec.get('recall@1')}/{rec.get('recall@3')}/{rec.get('recall@5')}"
    return head, saved, rec


def check_simulator(run: Path) -> tuple[str, Any, Any]:
    from simulator.run import SessionPlan, SessionResult, Turn, summarize

    saved = _load(run / "summary.json")
    results = []
    for r in _rows(run / "sessions.jsonl"):
        plan = dict(r["plan"])
        plan["turns"] = [Turn(**t) for t in plan["turns"]]
        results.append(SessionResult(plan=SessionPlan(**plan), turns=r["turns"], decision=r.get("decision")))
    rec = summarize(results)
    o = rec["overall"]
    head = (f"{run.name}: sessions={o['sessions']} turns={o['turns']} http_errors={o['http_errors']} "
            f"faulted={o['faulted_sessions']} escalation={o['escalation_rate']}")
    return head, {k: saved[k] for k in rec}, rec


def check_kappa(run: Path) -> tuple[str, Any, Any]:
    from evals.judge.kappa import analyse, load_labels

    saved = _load(run / "summary.json")
    rec = analyse(load_labels(ROOT / "evals" / "human_eval" / "labels"))
    for block in rec["labels"].values():
        block.pop("_consensus", None)
    kappas = {f"{lab}/{j.removeprefix('llm_judge_')}": res["vs_consensus"]["kappa"]
              for lab, b in rec["labels"].items() for j, res in b["judges"].items()}
    head = f"{run.name}: judge kappa " + ", ".join(f"{k}={v}" for k, v in kappas.items())
    return head, saved["labels"], rec["labels"]


def check_oracle_kappa(run: Path) -> tuple[str, Any, Any]:
    from evals.judge.oracle_kappa import compare

    saved = _load(run / "summary.json")
    rec = json.loads(json.dumps([compare(ROOT / r["sample"], ROOT / r["judge"]) for r in saved]))
    head = f"{run.name}: " + ", ".join(
        f"{Path(r['judge']).stem.removeprefix('llm_judge_')}={r['vs_outcome_oracle']['kappa']}" for r in rec)
    return head, saved, rec


def check_drift(run: Path) -> tuple[str, Any, Any]:
    from evals.drift.drift import compare_samples, eval_turns, sim_turns

    saved = _load(run / "summary.json")
    config = _load(run / "config.json")
    turns = sim_turns(SIM_RUNS / config["sim_run"])
    rec: dict[str, Any] = {}
    if config.get("baseline_eval"):
        (name,) = saved
        rec[name] = compare_samples(eval_turns(config["baseline_eval"]), turns, ("scenario", "intent", "length"))
    elif config.get("current_sim_run"):
        (name,) = saved
        rec[name] = compare_samples(turns, sim_turns(Path(config["current_sim_run"])),
                                    ("scenario", "intent", "length", "outcome", "tool_error"))
    else:
        base_phase = config["baseline_phase"]
        base = [t for t in turns if t["phase"] == base_phase]
        for name in saved:
            phase = name.split("→")[1].strip()
            rec[name] = compare_samples(base, [t for t in turns if t["phase"] == phase],
                                        ("scenario", "intent", "length", "outcome", "tool_error"))
    psi = {n: {f: v["psi"] for f, v in c.items() if isinstance(v, dict) and "psi" in v} for n, c in rec.items()}
    head = f"{run.name.split('_drift_')[1]}: PSI " + "; ".join(
        f"{n}: " + ", ".join(f"{f}={v}" for f, v in p.items()) for n, p in psi.items())
    return head, saved, rec


def classify(run: Path) -> str | None:
    if run.parent == SIM_RUNS:
        return "simulator" if (run / "sessions.jsonl").exists() else None
    name = run.name
    if "_redteam_" in name:
        return "redteam"
    if "_retrieval" in name:
        return "retrieval"
    if "_oracle_kappa_" in name:
        return "oracle_kappa"
    if name.endswith("_kappa"):
        return "kappa"
    if "_drift_" in name:
        return "drift"
    if "_shadow_" in name:
        return None  # shadow summaries compare two live replays; re-run them with `make reproduce-live`
    return "eval" if (run / "raw.jsonl").exists() else None


CHECKS: dict[str, Callable[[Path], tuple[str, Any, Any]]] = {
    "eval": check_eval, "redteam": check_redteam, "retrieval": check_retrieval,
    "simulator": check_simulator, "kappa": check_kappa, "drift": check_drift,
    "oracle_kappa": check_oracle_kappa,
}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--only", nargs="+", choices=sorted(CHECKS), help="limit to these result types")
    p.add_argument("--latest-kappa-only", action="store_true", default=True,
                   help="older kappa folders were computed from earlier label files; check the newest only")
    args = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # drift labels contain "→"; Windows consoles default to cp1252

    runs = sorted(d for d in RESULTS.iterdir() if d.is_dir()) + sorted(d for d in SIM_RUNS.iterdir() if d.is_dir())
    kappa_runs = [d for d in runs if classify(d) == "kappa"]
    failed, checked, skipped = 0, 0, []
    for run in runs:
        kind = classify(run)
        if kind is None or (args.only and kind not in args.only) or not (run / "summary.json").exists():
            skipped.append(run.name)
            continue
        if kind == "kappa" and args.latest_kappa_only and run != kappa_runs[-1]:
            skipped.append(run.name)
            continue
        checked += 1
        try:
            head, saved, rec = CHECKS[kind](run)
            # same serialisation as the saved file: tuples become lists, a None key becomes "null"
            problems = diff(saved, json.loads(json.dumps(rec, default=str)))
        except Exception as e:  # a broken result folder is a failure, not a crash
            head, problems = run.name, [f"error: {type(e).__name__}: {e}"]
        status = "OK  " if not problems else "FAIL"
        failed += bool(problems)
        print(f"[{status}] {kind:9} {head}")
        for line in problems[:5]:
            print(f"         {line}")
    print(f"\n{checked - failed}/{checked} result folders reproduce from raw data"
          f" ({len(skipped)} skipped: shadow replays, older kappa runs, folders without raw data)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
