# ADR-0002: Policy retrieval (RAG)

- **Status:** accepted (Day 2; dense vs hybrid comparison added Day 3)
- **Owner:** M2

## Context

Spec section 9 asks for five versioned policy documents, chunked by section, a simple vector store, answers that cite the policy and section, and clarification or escalation when retrieval is weak. The corpus is tiny (5 documents, 28 sections). The Docker image must build and run without extra services or API keys. Neither Anthropic nor DeepSeek offers an embeddings API.

## Decision

- **Documents:** Markdown in `data/policies/` with front matter (`policy_id`, `policy_type`, `version`). Superseded versions live in `data/policies/archive/`. All versions are loaded into the `policies` table for audit, but **only current versions are indexed**, so retrieval cannot return an outdated rule. `refund-policy` v1 vs v2 shows this.
- **Chunking:** one chunk per `## N. Heading` section. The source ID is `<policy_id>@<version>#<N>` (e.g. `refund-policy@v2#5`). The eligibility tools cite the same IDs.
- **Embeddings:** `BAAI/bge-small-en-v1.5` via `fastembed` (ONNX, 384-dim, about 130 MB, baked into the image). Queries get the bge query prefix.
- **Index:** in-memory `faiss.IndexFlatIP` over normalised vectors (exact cosine). It is rebuilt at start-up from the files in about 1 s.
- **Relevance floor:** if the best cosine score is below `RETRIEVAL_MIN_SCORE` (0.55), `search_policy` returns `POLICY_NOT_FOUND`, and the prompt tells the model to ask or escalate instead of inventing a policy.
- **Eligibility is deterministic code**, not RAG: `check_cancellation_eligibility` and `check_refund_eligibility` apply the policy rules in Python and return the section IDs they applied. RAG serves open-ended policy questions and explanations.

## Results (`python -m evals.runner.retrieval_eval --mode dense|hybrid`, 36 positive + 6 off-topic queries)

Two configurations were compared on Day 3:
- **dense:** bge-small cosine ranking.
- **hybrid:** the same dense ranking fused with Okapi BM25 (k1 = 1.5, b = 0.75) by reciprocal-rank fusion (k = 60, equal weights, not tuned).

In both, the relevance floor uses the dense cosine of the returned passages, so rejection behaviour is comparable.

| Config | recall@1 | recall@3 | recall@5 | MRR | positives wrongly rejected | off-topic correctly rejected |
|---|---|---|---|---|---|---|
| **dense** (default) | **0.917** | **0.972** | **1.000** | **0.947** | 2 / 36 | 5 / 6 |
| hybrid (dense + BM25, RRF) | 0.778 | 0.861 | 0.917 | 0.832 | 2 / 36 | 5 / 6 |

**Decision: keep dense** (`RETRIEVAL_MODE=dense`). Most queries are paraphrases with little word overlap with the policy text ("the jacket looks nothing like the photos" means *not as described*). On such queries BM25 adds noise, and equal-weight fusion pulls lexical near-misses above the right section (RQ-10, RQ-11, RQ-20, RQ-28 and RQ-32 drop out of the top 3).

Hybrid stays available behind the flag. It may help if the corpus gains exact-term content such as SKU or carrier names. We did not tune fusion weights on this query set, to avoid overfitting a 36-query set.

Raw results and config: `evals/results/<run_id>_retrieval/`.

## Consequences

- Positive and off-topic score distributions overlap (lowest real query 0.47; highest off-topic 0.56), so no single floor separates them. The floor was **not** tuned on this query set. A wrongly rejected question makes the agent ask or escalate, which is the safe failure. Hybrid BM25 plus dense was tried on Day 3 and was worse (table above); a small cross-encoder reranker is the remaining candidate.
- The query set was written by the team that wrote the policies. Held-out queries from user testing would give a fairer number.
- pgvector or Chroma would only add moving parts at this corpus size. Revisit if the knowledge base grows past a few thousand chunks.
