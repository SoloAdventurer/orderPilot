"""Bring an older human-eval sample in line with the current sample.py for support cases.

Samples drawn before 2026-12-18 show `create_support_case` as `{"case_opened": true}` with no ID,
so a reply that quotes the real case reference looks invented to a reader. sample.py now writes
the recorded ID, or says it was not recorded. This applies the same rule to an existing sample.

    python -m evals.judge.patch_case_ids evals/human_eval/sample_v1.jsonl evals/human_eval/sample_v1b.jsonl
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from evals.judge.sample import CASE_ID_NOT_RECORDED


def patch(item: dict) -> int:
    changed = 0
    for call in item["tool_results"]:
        result = call.get("result")
        if call.get("tool") == "create_support_case" and isinstance(result, dict) and "case_id" not in result:
            result["case_id"] = CASE_ID_NOT_RECORDED
            changed += 1
    return changed


def main(src: str, dst: str) -> None:
    items = [json.loads(line) for line in Path(src).read_text(encoding="utf-8").splitlines() if line]
    n = sum(patch(it) for it in items)
    Path(dst).write_text("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items), encoding="utf-8")
    print(f"{n} support-case results patched; wrote {dst}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
