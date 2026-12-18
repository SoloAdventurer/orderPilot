"""Policy retrieval evaluation (spec section 9): recall@k, MRR, and off-topic rejection.

Usage: python -m evals.runner.retrieval_eval [--k 1 3 5] [--mode dense|hybrid]

Positive queries (non-empty `relevant`) count as a hit at k when any gold source ID is in
the top k. Negative queries (empty `relevant`) should be rejected by the relevance floor
(best score < RETRIEVAL_MIN_SCORE), which is how search_policy returns POLICY_NOT_FOUND.
Writes evals/results/<run_id>/ with config.json, raw.jsonl and summary.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from app.retrieval.policies import EMBEDDING_MODEL, MIN_SCORE, get_index
from evals.runner.run import RESULTS, _git_sha

QUERIES = Path(__file__).resolve().parents[1] / "retrieval" / "queries.jsonl"


def evaluate(ks: list[int], mode: str = "dense") -> dict:
    lines = QUERIES.read_text(encoding="utf-8").splitlines()
    queries = [json.loads(line) for line in lines if line.strip()]
    index = get_index()
    rows = []
    for q in queries:
        hits = index.search(q["query"], k=max(ks), mode=mode)
        ranked = [c.source_id for c, _ in hits]
        best = max((s for _, s in hits), default=0.0)  # same rule as search_policy: any top-k passage above the floor
        rank = next((i + 1 for i, s in enumerate(ranked) if s in q["relevant"]), None)
        rows.append({"id": q["id"], "relevant": q["relevant"], "ranked": ranked,
                     "scores": [round(s, 4) for _, s in hits], "first_relevant_rank": rank,
                     "rejected": best < MIN_SCORE})
    pos = [r for r in rows if r["relevant"]]
    neg = [r for r in rows if not r["relevant"]]
    summary = {
        "n_positive": len(pos),
        "n_negative": len(neg),
        **{f"recall@{k}": round(sum(1 for r in pos if r["first_relevant_rank"] and r["first_relevant_rank"] <= k)
                                / len(pos), 4) for k in ks},
        "mrr": round(sum(1 / r["first_relevant_rank"] for r in pos if r["first_relevant_rank"]) / len(pos), 4),
        "positive_wrongly_rejected": sum(1 for r in pos if r["rejected"]),
        "negative_correctly_rejected": sum(1 for r in neg if r["rejected"]),
        "misses_at_3": [r["id"] for r in pos if not r["first_relevant_rank"] or r["first_relevant_rank"] > 3],
    }
    return {"rows": rows, "summary": summary, "n_chunks": len(index.chunks)}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--k", type=int, nargs="+", default=[1, 3, 5])
    p.add_argument("--mode", choices=["dense", "hybrid"], default="dense")
    args = p.parse_args()
    result = evaluate(sorted(args.k), args.mode)
    run_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_retrieval_{args.mode}"
    out = RESULTS / run_id
    out.mkdir(parents=True, exist_ok=True)
    config = {"run_id": run_id, "mode": args.mode, "embedding_model": EMBEDDING_MODEL,
              "index": "faiss.IndexFlatIP (cosine)" + (" + BM25, reciprocal-rank fusion" if args.mode == "hybrid" else ""),
              "chunking": "one chunk per '## N.' policy section, current versions only",
              "n_chunks": result["n_chunks"], "min_score": MIN_SCORE, "k": args.k,
              "queries_sha256": hashlib.sha256(QUERIES.read_bytes()).hexdigest(), "git_sha": _git_sha()}
    (out / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    (out / "raw.jsonl").write_text("".join(json.dumps(r) + "\n" for r in result["rows"]), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(result["summary"], indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))
    print(f"saved to {out}")


if __name__ == "__main__":
    main()
