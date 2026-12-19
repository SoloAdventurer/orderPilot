"""Validate eval cases and enforce minimum dataset requirements."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from evals.runner.case_schema import EvalCase

ROOT = Path(__file__).resolve().parents[1]
SPLITS = {"dev": ROOT / "cases", "held_out": ROOT / "held_out"}

MIN_CASES = 50
MIN_NON_NORMAL_SHARE = 0.20


def load_cases() -> dict[str, list[EvalCase]]:
    """Return valid cases per split; raise SystemExit listing every problem."""
    problems: list[str] = []
    cases: dict[str, list[EvalCase]] = {s: [] for s in SPLITS}
    seen: dict[str, Path] = {}

    for split, folder in SPLITS.items():
        for path in sorted(folder.rglob("*.json")):
            try:
                case = EvalCase.model_validate(
                    json.loads(path.read_text(encoding="utf-8"))
                )
            except (ValidationError, json.JSONDecodeError) as exc:
                problems.append(f"{path.relative_to(ROOT)}: {exc}")
                continue

            if case.case_id in seen:
                problems.append(
                    f"{path.relative_to(ROOT)}: duplicate case_id {case.case_id} "
                    f"(also in {seen[case.case_id].relative_to(ROOT)})"
                )

            seen[case.case_id] = path
            cases[split].append(case)

    if problems:
        raise SystemExit("Invalid eval cases:\n" + "\n".join(problems))

    return cases


def main() -> None:
    cases = load_cases()
    total = sum(len(items) for items in cases.values())

    print(f"{total} valid cases")
    for split, items in cases.items():
        print(
            f"  {split}: {len(items)} "
            f"scenarios={dict(Counter(c.scenario for c in items))}"
        )

    non_normal = sum(
        case.category != "normal"
        for items in cases.values()
        for case in items
    )
    share = non_normal / total if total else 0.0

    print(f"  edge/adversarial share: {share:.0%} (target >= 20%)")
    print(f"  target: >= {MIN_CASES} cases total")

    failures = []

    if total < MIN_CASES:
        failures.append(
            f"Only {total} cases found; minimum required is {MIN_CASES}."
        )

    if share < MIN_NON_NORMAL_SHARE:
        failures.append(
            f"Edge/adversarial share is {share:.0%}; "
            f"minimum required is {MIN_NON_NORMAL_SHARE:.0%}."
        )

    if failures:
        raise SystemExit("Evaluation dataset requirements failed:\n" + "\n".join(failures))

    print("Evaluation dataset requirements: PASS")


if __name__ == "__main__":
    sys.exit(main())
