"""Drift test: PSI and two-sample KS on request features (spec section 14, rubric C10).

    python -m evals.drift.drift --sim-run simulator/runs/<run_id>                       # baseline phase vs the others
    python -m evals.drift.drift --sim-run simulator/runs/<A> --current-sim-run simulator/runs/<B>
    python -m evals.drift.drift --baseline-eval dev --sim-run simulator/runs/<run_id>   # eval set vs live traffic

Features (all available without message text, so nothing personal is stored):
  - request scenario mix       -> PSI (input side: what customers asked for, from the simulator plan / case file)
  - intent distribution        -> PSI (categorical; the agent's classified intent, "none" if it did not finish)
  - request length (chars)     -> KS two-sample test + PSI on 10 baseline-quantile bins
  - outcome distribution       -> PSI (answer / clarify / request_approval / escalate / decline)
  - tool-error rate per turn   -> PSI on {error, ok}

PSI = sum((cur_i - base_i) * ln(cur_i / base_i)), with empty bins floored at 1e-4.
Thresholds (common credit-scoring convention): < 0.10 stable, 0.10-0.25 moderate, > 0.25 significant.
KS: drift when p < 0.05 (asymptotic Kolmogorov distribution with the usual effective-n correction).
Writes evals/results/<ts>_drift_<label>/{config.json, summary.json, report.md}.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PSI_FLOOR = 1e-4
PSI_MODERATE, PSI_SIGNIFICANT = 0.10, 0.25
KS_ALPHA = 0.05


def _level(psi: float) -> str:
    return "stable" if psi < PSI_MODERATE else "moderate" if psi <= PSI_SIGNIFICANT else "significant"


def _psi_from_counts(base: Counter, cur: Counter, bins: list[Any]) -> dict[str, Any]:
    nb, nc = sum(base.values()), sum(cur.values())
    rows, total = {}, 0.0
    for b in bins:
        p_base = max(base[b] / nb, PSI_FLOOR) if nb else PSI_FLOOR
        p_cur = max(cur[b] / nc, PSI_FLOOR) if nc else PSI_FLOOR
        contrib = (p_cur - p_base) * math.log(p_cur / p_base)
        total += contrib
        rows[str(b)] = {"baseline": round(base[b] / nb, 4) if nb else 0.0,
                        "current": round(cur[b] / nc, 4) if nc else 0.0, "contribution": round(contrib, 4)}
    return {"psi": round(total, 4), "level": _level(total), "n_baseline": nb, "n_current": nc, "bins": rows}


def psi_categorical(baseline: list[str], current: list[str]) -> dict[str, Any]:
    base, cur = Counter(baseline), Counter(current)
    return _psi_from_counts(base, cur, sorted(set(base) | set(cur), key=str))


def psi_numeric(baseline: list[float], current: list[float], n_bins: int = 10) -> dict[str, Any]:
    """PSI on bins cut at the baseline's quantiles (so each baseline bin holds ~10%)."""
    s = sorted(baseline)
    edges = sorted({s[min(len(s) - 1, int(len(s) * q / n_bins))] for q in range(1, n_bins)})

    def bin_of(x: float) -> int:
        return bisect.bisect_right(edges, x)

    res = _psi_from_counts(Counter(map(bin_of, baseline)), Counter(map(bin_of, current)), list(range(len(edges) + 1)))
    labels = ["<" + str(edges[0])] + [f"{edges[i - 1]}-{edges[i]}" for i in range(1, len(edges))] + [f">={edges[-1]}"] \
        if edges else ["all"]
    res["bins"] = {labels[int(k)]: v for k, v in res["bins"].items()}
    return res


def _kolmogorov_sf(x: float) -> float:
    """P(K > x) for the Kolmogorov distribution."""
    if x < 0.27:
        return 1.0
    total = sum((-1) ** (k - 1) * math.exp(-2 * k * k * x * x) for k in range(1, 101))
    return max(0.0, min(1.0, 2 * total))


def ks_two_sample(baseline: list[float], current: list[float]) -> dict[str, Any]:
    a, b = sorted(baseline), sorted(current)
    n, m = len(a), len(b)
    if not n or not m:
        return {"statistic": None, "p_value": None, "drift": False, "n_baseline": n, "n_current": m}
    d = 0.0
    for x in sorted(set(a) | set(b)):
        d = max(d, abs(bisect.bisect_right(a, x) / n - bisect.bisect_right(b, x) / m))
    en = math.sqrt(n * m / (n + m))
    p = _kolmogorov_sf((en + 0.12 + 0.11 / en) * d)
    return {"statistic": round(d, 4), "p_value": round(p, 6), "drift": p < KS_ALPHA, "n_baseline": n, "n_current": m,
            "median_baseline": a[n // 2], "median_current": b[m // 2]}


# ---------- feature extraction ----------

def sim_turns(run_dir: Path) -> list[dict[str, Any]]:
    """One record per customer turn of a simulator run (approval clicks are not requests)."""
    out = []
    for line in (run_dir / "sessions.jsonl").read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        s = json.loads(line)
        plan = s["plan"]
        for i, t in enumerate(s["turns"]):
            msg = plan["turns"][i]["message"] if i < len(plan["turns"]) else ""
            out.append({"phase": plan["phase"], "scenario": plan["scenario"], "intent": t.get("intent") or "none",
                        "outcome": t.get("outcome") or "error", "chars": t.get("message_chars", len(msg)),
                        "tool_error": "error" if t.get("tool_errors") else "ok"})
    return out


def eval_turns(split: str) -> list[dict[str, Any]]:
    """Expected intents and message lengths of the eval set (the distribution the agent was tuned on)."""
    from evals.runner.validate_cases import load_cases

    out = []
    for name, cases in load_cases().items():
        if split not in (name, "all"):
            continue
        for c in cases:
            for msg in c.conversation:
                out.append({"phase": f"eval-{name}", "scenario": c.scenario, "intent": c.expected_intent.value,
                            "outcome": c.expected_outcome.value, "chars": len(msg), "tool_error": "ok"})
    return out


def compare_samples(base: list[dict], cur: list[dict], features: tuple[str, ...]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if "scenario" in features:
        out["scenario_psi"] = psi_categorical([r["scenario"] for r in base], [r["scenario"] for r in cur])
    if "intent" in features:
        out["intent_psi"] = psi_categorical([r["intent"] for r in base], [r["intent"] for r in cur])
    if "length" in features:
        out["length_ks"] = ks_two_sample([r["chars"] for r in base], [r["chars"] for r in cur])
        out["length_psi"] = psi_numeric([r["chars"] for r in base], [r["chars"] for r in cur])
    if "outcome" in features:
        out["outcome_psi"] = psi_categorical([r["outcome"] for r in base], [r["outcome"] for r in cur])
    if "tool_error" in features:
        out["tool_error_psi"] = psi_categorical([r["tool_error"] for r in base], [r["tool_error"] for r in cur])
    flags = [k for k, v in out.items() if (v.get("level") == "significant") or v.get("drift")]
    out["drift_detected"] = flags
    return out


def to_markdown(label: str, comparisons: dict[str, dict[str, Any]], notes: list[str]) -> str:
    lines = [f"# Drift report: {label}", ""] + notes + ["",
             "| Comparison | Scenario PSI (input) | Intent PSI (classified) | Length KS D (p) | Length PSI | Outcome PSI "
             "| Tool-error PSI | Drift flagged on |",
             "|---|---|---|---|---|---|---|---|"]
    for name, c in comparisons.items():
        def psi(k):
            return f"{c[k]['psi']} ({c[k]['level']})" if k in c else "—"
        ks = c.get("length_ks", {})
        ks_txt = f"{ks['statistic']} (p={ks['p_value']:.3g})" if ks.get("statistic") is not None else "—"
        lines.append(f"| {name} | {psi('scenario_psi')} | {psi('intent_psi')} | {ks_txt} | {psi('length_psi')} | {psi('outcome_psi')} | "
                     f"{psi('tool_error_psi')} | {', '.join(c['drift_detected']) or 'nothing'} |")
    lines += ["", "PSI: < 0.10 stable, 0.10–0.25 moderate, > 0.25 significant. KS: drift when p < 0.05.", ""]
    for name, c in comparisons.items():
        lines += [f"## {name}", ""]
        for key in ("scenario_psi", "intent_psi", "outcome_psi"):
            if key in c:
                lines += [f"**{key.replace('_psi', '')}** (n = {c[key]['n_baseline']} → {c[key]['n_current']})", "",
                          "| Bin | Baseline | Current | PSI contribution |", "|---|---|---|---|"]
                lines += [f"| {b} | {v['baseline']} | {v['current']} | {v['contribution']} |"
                          for b, v in c[key]["bins"].items()]
                lines.append("")
        if "length_ks" in c and c["length_ks"].get("statistic") is not None:
            k = c["length_ks"]
            lines += [f"**request length**: median {k['median_baseline']} → {k['median_current']} chars, "
                      f"KS D = {k['statistic']}, p = {k['p_value']:.3g}", ""]
    return "\n".join(lines)


def _git_sha() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--sim-run", required=True, help="simulator/runs/<run_id>")
    p.add_argument("--current-sim-run", help="compare against a second simulator run instead of phases")
    p.add_argument("--baseline-eval", choices=["dev", "held_out", "all"],
                   help="use the eval set as the baseline and the whole simulator run as current (intent + length)")
    p.add_argument("--baseline-phase", default="baseline")
    args = p.parse_args()

    sim = Path(args.sim_run)
    turns = sim_turns(sim)
    comparisons: dict[str, dict[str, Any]] = {}
    all_features = ("scenario", "intent", "length", "outcome", "tool_error")
    if args.baseline_eval:
        label = f"eval-{args.baseline_eval}_vs_{sim.name}"
        comparisons[f"eval {args.baseline_eval} (expected intents) → simulator, all phases"] = compare_samples(
            eval_turns(args.baseline_eval), turns, ("scenario", "intent", "length"))
        notes = ["Baseline: the eval cases' customer messages and **expected** intents (what the agent was tuned "
                 "on). Current: every customer turn of the simulator run with the agent's **classified** intent "
                 "(`none` when it did not call finish). Outcome and tool errors are not compared because the "
                 "eval set has no fault mix."]
    elif args.current_sim_run:
        cur = sim_turns(Path(args.current_sim_run))
        label = f"{sim.name}_vs_{Path(args.current_sim_run).name}"
        comparisons[f"{sim.name} → {Path(args.current_sim_run).name}"] = compare_samples(turns, cur, all_features)
        notes = ["Baseline: every customer turn of the first simulator run. Current: the second run."]
    else:
        label = f"{sim.name}_phases"
        base = [t for t in turns if t["phase"] == args.baseline_phase]
        for phase in sorted({t["phase"] for t in turns} - {args.baseline_phase}, key=["incident", "recovery"].index
                            if {t["phase"] for t in turns} <= {"baseline", "incident", "recovery"} else str):
            cur = [t for t in turns if t["phase"] == phase]
            comparisons[f"{args.baseline_phase} → {phase}"] = compare_samples(base, cur, all_features)
        notes = [f"Baseline: customer turns in the `{args.baseline_phase}` phase. Current: each later phase of the "
                 "same seeded run. The incident phase injects tool faults into 70% of sessions, so outcome and "
                 "tool-error drift is expected there and absent in recovery; request intent and length come from "
                 "the same scenario mix in every phase, so they should stay stable. This makes the phase split a "
                 "positive and a negative control for the detector."]
    out = ROOT / "evals" / "results" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_drift_{label}"[:200]
    out.mkdir(parents=True)
    config = {"sim_run": sim.name, "current_sim_run": args.current_sim_run, "baseline_eval": args.baseline_eval,
              "baseline_phase": args.baseline_phase, "thresholds": {"psi_moderate": PSI_MODERATE,
              "psi_significant": PSI_SIGNIFICANT, "ks_alpha": KS_ALPHA}, "git_sha": _git_sha()}
    (out / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(comparisons, indent=2), encoding="utf-8")
    md = to_markdown(label, comparisons, notes)
    (out / "report.md").write_text(md, encoding="utf-8")
    print(md.split("\n## ")[0])
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
