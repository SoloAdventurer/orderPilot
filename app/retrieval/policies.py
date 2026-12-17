"""Policy RAG (spec section 9): section-level chunks, dense embeddings, FAISS index.

Each `## N. Heading` section of a current policy file in data/policies/ is one chunk with
source ID `<policy_id>@<version>#<N>`. Superseded versions live in data/policies/archive/;
they are loaded into the `policies` table for audit but never indexed, so retrieval can
only return the version in force.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
# bge models are trained with this prefix on the query side only.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
# Below this cosine similarity the best passage is treated as "no relevant policy".
MIN_SCORE = float(os.getenv("RETRIEVAL_MIN_SCORE", "0.55"))

_FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n", re.S)
_SECTION = re.compile(r"^## (\d+)\. (.+)$", re.M)


@dataclass(frozen=True)
class PolicyDoc:
    policy_id: str
    policy_type: str
    version: str
    title: str
    body: str
    current: bool


@dataclass(frozen=True)
class Chunk:
    source_id: str
    policy_id: str
    policy_type: str
    version: str
    section: str
    text: str


def parse_policy(path: Path, current: bool) -> PolicyDoc:
    raw = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = _FRONT_MATTER.match(raw)
    if not m:
        raise ValueError(f"{path.name}: missing front matter")
    meta = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    meta = {k.strip(): v.strip() for k, v in meta.items()}
    return PolicyDoc(meta["policy_id"], meta["policy_type"], meta["version"], meta["title"],
                     raw[m.end():].strip(), current)


def load_policies(directory: Path = POLICY_DIR) -> list[PolicyDoc]:
    docs = [parse_policy(p, current=True) for p in sorted(directory.glob("*.md"))]
    docs += [parse_policy(p, current=False) for p in sorted((directory / "archive").glob("*.md"))]
    return docs


def chunk_policy(doc: PolicyDoc) -> list[Chunk]:
    heads = list(_SECTION.finditer(doc.body))
    chunks = []
    for i, h in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(doc.body)
        body = doc.body[h.end():end].strip()
        number, heading = h.group(1), h.group(2).strip()
        chunks.append(Chunk(
            source_id=f"{doc.policy_id}@{doc.version}#{number}",
            policy_id=doc.policy_id,
            policy_type=doc.policy_type,
            version=doc.version,
            section=f"{number}. {heading}",
            text=body,
        ))
    return chunks


class PolicyIndex:
    """In-memory FAISS inner-product index over normalised embeddings (= cosine similarity)."""

    def __init__(self, chunks: list[Chunk], model_name: str = EMBEDDING_MODEL):
        import faiss
        from fastembed import TextEmbedding

        self.chunks = chunks
        self._model = TextEmbedding(model_name)
        # Embed title + heading + text so short sections still carry their topic.
        titles = {c.policy_id: c.policy_id.replace("-", " ") for c in chunks}
        docs = [f"{titles[c.policy_id]} - {c.section}\n{c.text}" for c in chunks]
        vectors = self._embed(docs)
        self._index = faiss.IndexFlatIP(vectors.shape[1])
        self._index.add(vectors)

    def _embed(self, texts: list[str]) -> np.ndarray:
        vecs = np.asarray(list(self._model.embed(texts)), dtype="float32")
        return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)

    def search(self, query: str, k: int = 3, policy_type: str | None = None) -> list[tuple[Chunk, float]]:
        q = self._embed([QUERY_PREFIX + query])
        scores, ids = self._index.search(q, len(self.chunks))  # tiny corpus: rank all, then filter
        hits = [(self.chunks[i], float(s)) for i, s in zip(ids[0], scores[0], strict=True) if i >= 0]
        if policy_type:
            hits = [h for h in hits if h[0].policy_type == policy_type]
        return hits[:k]


_index: PolicyIndex | None = None
_lock = threading.Lock()


def get_index() -> PolicyIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                chunks = [c for d in load_policies() if d.current for c in chunk_policy(d)]
                _index = PolicyIndex(chunks)
    return _index
