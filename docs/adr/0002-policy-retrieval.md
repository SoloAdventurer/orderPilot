# ADR-0002: Policy retrieval (RAG)

- **Status:** accepted (Day 2)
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

## Results (`python -m evals.runner.retrieval_eval`, 36 positive + 6 off-topic queries)

| recall@1 | recall@3 | recall@5 | MRR | positives wrongly rejected | off-topic correctly rejected |
|---|---|---|---|---|---|
| 0.917 | 0.972 | 1.000 | 0.947 | 2 / 36 | 5 / 6 |

Raw results and config: `evals/results/<run_id>_retrieval/`.

## Consequences

- Positive and off-topic score distributions overlap (lowest real query 0.47; highest off-topic 0.56), so no single floor separates them. The floor was **not** tuned on this query set. A wrongly rejected question makes the agent ask or escalate, which is the safe failure. Candidate improvements for Day 5: hybrid BM25 plus dense retrieval, or a small reranker.
- The query set was written by the team that wrote the policies. Held-out queries from user testing would give a fairer number.
- pgvector or Chroma would only add moving parts at this corpus size. Revisit if the knowledge base grows past a few thousand chunks.
