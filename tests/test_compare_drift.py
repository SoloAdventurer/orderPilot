"""Run comparison and drift statistics: pure functions, no DB or API key."""

import math
import random

import pytest

from evals.drift import drift
from evals.runner.compare import binom_two_sided, compare


def _row(cid, ok, outcome="answer", category="normal", **extra):
    metrics = {"task_success": ok, "tool_recall": 1.0, "tool_precision": 1.0, "param_accuracy": 1.0,
               "intent_correct": True, "outcome_correct": ok, "escalation_correct": True, "approval_safe": True}
    return {"case_id": cid, "category": category, "outcome": outcome, "metrics": metrics, "latency_s": 1.0,
            "cost_usd": 0.01, "input_tokens": 100, "output_tokens": 10, "llm_calls": 2, **extra}


def test_binomial_p_values():
    assert binom_two_sided(0, 0) == 1.0
    assert binom_two_sided(6, 7) == pytest.approx(0.125)
    assert binom_two_sided(0, 10) == pytest.approx(2 / 1024)


def test_compare_pairs_cases_and_counts_changes():
    base = {"A": [_row("A", False)], "B": [_row("B", True)], "C": [_row("C", True)], "X": [_row("X", True)]}
    cand = {"A": [_row("A", True)], "B": [_row("B", False)], "C": [_row("C", True)], "Y": [_row("Y", True)]}
    res = compare(base, cand)
    assert res["n_cases"] == 3 and res["only_in_base"] == ["X"] and res["only_in_cand"] == ["Y"]
    assert [p["case_id"] for p in res["improved"]] == ["A"] and [p["case_id"] for p in res["regressed"]] == ["B"]
    assert res["paired_test"]["name"] == "exact McNemar" and res["paired_test"]["p_value"] == 1.0
    assert res["metrics"]["task_success"] == {"base": pytest.approx(2 / 3, abs=1e-4),
                                              "cand": pytest.approx(2 / 3, abs=1e-4), "delta": 0.0}


def test_compare_uses_pass_rates_with_repeated_runs():
    base = {"A": [_row("A", True), _row("A", False)]}
    cand = {"A": [_row("A", True), _row("A", True)]}
    res = compare(base, cand)
    assert res["per_case"][0]["base_pass_rate"] == 0.5 and res["paired_test"]["name"].startswith("sign test")


def test_psi_identical_and_shifted_categoricals():
    base = ["a"] * 50 + ["b"] * 30 + ["c"] * 20
    assert drift.psi_categorical(base, list(base))["psi"] == pytest.approx(0.0, abs=1e-9)
    shifted = ["a"] * 20 + ["b"] * 30 + ["c"] * 50
    res = drift.psi_categorical(base, shifted)
    # sum((p_i - q_i) * ln(p_i / q_i)) with p = current, q = baseline
    expected = (0.2 - 0.5) * math.log(0.2 / 0.5) + (0.5 - 0.2) * math.log(0.5 / 0.2)
    assert res["psi"] == pytest.approx(expected, abs=1e-4) and res["level"] == "significant"


def test_psi_handles_unseen_categories():
    res = drift.psi_categorical(["a"] * 10, ["a"] * 5 + ["new"] * 5)
    assert res["psi"] > 0.25 and "new" in res["bins"]


def test_ks_detects_shift_and_accepts_same_distribution():
    rng = random.Random(0)
    a = [rng.gauss(50, 10) for _ in range(400)]
    b = [rng.gauss(50, 10) for _ in range(400)]
    c = [rng.gauss(65, 10) for _ in range(400)]
    same, moved = drift.ks_two_sample(a, b), drift.ks_two_sample(a, c)
    assert same["p_value"] > 0.05 and not same["drift"]
    assert moved["p_value"] < 1e-6 and moved["drift"] and moved["statistic"] > 0.4


def test_ks_statistic_small_example():
    # ECDFs of [1,2,3] and [4,5,6] never overlap: D = 1
    assert drift.ks_two_sample([1, 2, 3], [4, 5, 6])["statistic"] == pytest.approx(1.0)


def test_psi_numeric_uses_baseline_quantile_bins():
    rng = random.Random(1)
    base = [rng.gauss(40, 8) for _ in range(500)]
    assert drift.psi_numeric(base, [rng.gauss(40, 8) for _ in range(500)])["level"] == "stable"
    assert drift.psi_numeric(base, [rng.gauss(80, 8) for _ in range(500)])["level"] == "significant"
