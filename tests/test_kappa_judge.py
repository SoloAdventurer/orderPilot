"""Cohen's kappa, label loading, consensus and the LLM judge's parsing. No DB, no API key."""

import csv

import pytest

from app.agent.llm import ScriptedLLM
from evals.judge import kappa
from evals.judge.judge import item_text, judge_item
from evals.judge.sample import stratified_sample


def test_kappa_textbook_example():
    # Classic 2x2 example: 20 yes/yes, 5 yes/no, 10 no/yes, 15 no/no -> p_o 0.7, p_e 0.5, kappa 0.4
    a = ["y"] * 20 + ["y"] * 5 + ["n"] * 10 + ["n"] * 15
    b = ["y"] * 20 + ["n"] * 5 + ["y"] * 10 + ["n"] * 15
    assert kappa.cohen_kappa(a, b) == pytest.approx(0.4)


def test_kappa_edge_cases():
    assert kappa.cohen_kappa(["y", "n", "y"], ["y", "n", "y"]) == pytest.approx(1.0)
    assert kappa.cohen_kappa(["y", "y"], ["y", "y"]) is None  # chance agreement 1: undefined
    assert kappa.cohen_kappa(["y", "n"], ["n", "y"]) == pytest.approx(-1.0)
    assert kappa.cohen_kappa([], []) is None
    with pytest.raises(ValueError):
        kappa.cohen_kappa(["y"], [])


def test_majority_drops_ties_and_single_votes():
    humans = {"a": {"1": "yes", "2": "yes", "3": "no"}, "b": {"1": "yes", "2": "no"}, "c": {"1": "no", "2": "no"}}
    assert kappa.majority(humans) == {"1": "yes", "2": "no"}  # item 3 has one vote only
    assert kappa.majority({"a": {"1": "yes"}, "b": {"1": "no"}}) == {}  # tie


def _write(path, rows):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["item_id", "resolution", "grounded", "comment"])
        w.writerows(rows)


def test_analyse_end_to_end(tmp_path):
    items = [f"HE-{i:03d}" for i in range(1, 11)]
    truth = ["correct"] * 6 + ["incorrect"] * 4
    _write(tmp_path / "rater_a.csv", [[i, t, "yes", ""] for i, t in zip(items, truth)])
    _write(tmp_path / "rater_b.csv", [[i, t, "yes", ""] for i, t in zip(items, truth)])
    flipped = truth[:]
    flipped[0] = "incorrect"
    _write(tmp_path / "rater_c.csv", [[i, t, "", ""] for i, t in zip(items, flipped)])
    judge = truth[:]
    judge[9] = "correct"
    _write(tmp_path / "llm_judge_x.csv", [[i, t, "yes", ""] for i, t in zip(items, judge)])
    report = kappa.analyse(kappa.load_labels(tmp_path))
    res = report["labels"]["resolution"]
    assert report["humans"] == ["rater_a", "rater_b", "rater_c"] and report["judges"] == ["llm_judge_x"]
    assert res["consensus_items"] == 10
    j = res["judges"]["llm_judge_x"]["vs_consensus"]
    assert j["n"] == 10 and j["disagreements"] == ["HE-010"] and j["kappa"] == pytest.approx(0.7826, abs=1e-4)
    assert res["judges"]["llm_judge_x"]["meets_target"]
    assert report["labels"]["grounded"]["judges"]["llm_judge_x"]["vs_consensus"]["kappa"] is None  # all "yes"


def test_invalid_label_value_is_rejected(tmp_path):
    _write(tmp_path / "rater_a.csv", [["HE-001", "maybe", "yes", ""]])
    with pytest.raises(SystemExit):
        kappa.load_labels(tmp_path)


ITEM = {"item_id": "HE-001", "customer_id": "CUS-100", "conversation": ["Where is ORD-1001?"],
        "reference_note": "In transit.", "tool_results": [{"tool": "get_order", "result": {"status": "SHIPPED"}}],
        "agent": {"response": "It shipped.", "outcome": "answer", "intent": "track_order", "policy_sources": [],
                  "pending_action": None},
        "key": {"model": "secret-model", "prompt_version": "v9", "auto_task_success": True}}


def test_judge_sees_blind_item_and_parses_labels():
    text = item_text(ITEM)
    assert "secret-model" not in text and "v9" not in text and "auto_task_success" not in text
    llm = ScriptedLLM([[{"type": "tool_use", "id": "l1", "name": "label",
                         "input": {"resolution": "correct", "grounded": "yes", "rationale": "Status matches."}}]])
    row = judge_item(llm, "sys", ITEM)
    assert row["resolution"] == "correct" and row["grounded"] == "yes" and row["comment"] == "Status matches."


def test_judge_without_label_call_leaves_cells_blank():
    row = judge_item(ScriptedLLM([[{"type": "text", "text": "looks fine"}]]), "sys", ITEM)
    assert row["resolution"] == "" and row["grounded"] == ""


def test_stratified_sample_is_reproducible_and_oversamples_failures():
    rows = [{"case_id": f"C-{i % 20:03d}", "metrics": {"task_success": i % 5 != 0}, "n": i} for i in range(200)]
    a = stratified_sample(rows, 50, seed=1)
    b = stratified_sample(rows, 50, seed=1)
    assert [r["n"] for r in a] == [r["n"] for r in b] and len(a) == 50
    assert sum(not r["metrics"]["task_success"] for r in a) == 20  # 40% vs 20% in the pool
    assert len({id(r) for r in a}) == 50
