"""Validate every eval case file and report the split/category mix.

Usage: python -m evals.runner.validate_cases
Exits non-zero on any invalid case or duplicate case_id (used in CI).
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from evals.runner.case_schema import EvalCase

ROOT = Path(__file__).resolve().parents[1]
SPLITS = {"dev": ROOT / "cases", "held_out": ROOT / "held_out"}


def load_cases() -> dict[str, list[EvalCase]]:
    """Return valid cases per split; raise SystemExit listing every problem."""
    problems: list[str] = []
    cases: dict[str, list[EvalCase]] = {s: [] for s in SPLITS}
    seen: dict[str, Path] = {}
    for split, folder in SPLITS.items():
        for path in sorted(folder.rglob("*.json")):
            try:
                case = EvalCase.model_validate(json.loads(path.read_text(encoding="utf-8")))
            except (ValidationError, json.JSONDecodeError) as exc:
                problems.append(f"{path.relative_to(ROOT)}: {exc}")
                continue
            if case.case_id in seen:
                problems.append(f"{path.relative_to(ROOT)}: duplicate case_id {case.case_id} "
                                f"(also in {seen[case.case_id].relative_to(ROOT)})")
            seen[case.case_id] = path
            cases[split].append(case)
    if problems:
        raise SystemExit("Invalid eval cases:\n" + "\n".join(problems))
    return cases


def main() -> None:
    cases = load_cases()
    total = sum(len(v) for v in cases.values())
    print(f"{total} valid cases")
    for split, items in cases.items():
        print(f"  {split}: {len(items)}  scenarios={dict(Counter(c.scenario for c in items))}")
    non_normal = sum(c.category != "normal" for v in cases.values() for c in v)
    if total:
        print(f"  edge/adversarial share: {non_normal / total:.0%} (target >= 20%)")
    print("  target: >= 50 cases total, held-out split never used in prompts or exemplars")


if __name__ == "__main__":
    sys.exit(main())
