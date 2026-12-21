"""Token budget measurements for ADR-0005 from a saved eval run.

Usage: python scripts/context_budget.py evals/results/<run_id> [<run_id> ...]
"""

from __future__ import annotations

import json
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path


def pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(p * len(values)))]


def report(run_dir: Path) -> None:
    rows = [json.loads(line) for line in (run_dir / "raw.jsonl").read_text(encoding="utf-8").splitlines() if line]
    rows = [r for r in rows if r.get("llm_calls")]
    per_case = [r["input_tokens"] for r in rows]
    per_call = [r["input_tokens"] / r["llm_calls"] for r in rows]
    calls = [r["llm_calls"] for r in rows]
    tools = [len(r.get("tool_calls", [])) for r in rows]
    by_calls: dict[int, list[int]] = defaultdict(list)
    for r in rows:
        by_calls[r["llm_calls"]].append(r["input_tokens"])
    biggest = max(rows, key=lambda r: r["input_tokens"])

    print(f"{run_dir.name}  ({len(rows)} runs)")
    print(f"  input tokens/case  mean {st.mean(per_case):,.0f}  p50 {pct(per_case, .5):,}  "
          f"p95 {pct(per_case, .95):,}  max {max(per_case):,} ({biggest['case_id']})")
    print(f"  input tokens/call  mean {st.mean(per_call):,.0f}  p95 {pct(per_call, .95):,.0f}  max {max(per_call):,.0f}")
    print(f"  llm calls/case     mean {st.mean(calls):.2f}  max {max(calls)}")
    print(f"  tool calls/case    p50 {pct(tools, .5)}  max {max(tools)}")
    print(f"  output tokens/case mean {st.mean(r['output_tokens'] for r in rows):,.0f}  "
          f"max {max(r['output_tokens'] for r in rows):,}")
    print(f"  cost/case (USD)    mean {st.mean(r['cost_usd'] for r in rows):.4f}  "
          f"max {max(r['cost_usd'] for r in rows):.4f}")
    print("  mean input tokens by number of LLM calls:",
          ", ".join(f"{k}: {st.mean(v):,.0f}" for k, v in sorted(by_calls.items())))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for arg in sys.argv[1:]:
        report(Path(arg))
