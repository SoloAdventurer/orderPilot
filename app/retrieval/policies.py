"""Policy RAG (spec section 9): section-level chunks, dense embeddings, FAISS index.

Each `## N. Heading` section of a current policy file in data/policies/ is one chunk with
source ID `<policy_id>@<version>#<N>`. Superseded versions live in data/policies/archive/;
they are loaded into the `policies` table for audit but never indexed, so retrieval can
only return the version in force.
"""

from __future__ import annotations

import math
import os
import re
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.config import get_settings

POLICY_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
# bge models are trained with this prefix on the query side only.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
# Below this cosine similarity the best passage is treated as "no relevant policy".
MIN_SCORE = float(os.getenv("RETRIEVAL_MIN_SCORE", "0.55"))
RRF_K = 60  # reciprocal-rank fusion constant (standard value, not tuned)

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


def load_policies(directory: Path = POLICY_DIR, verify: bool = False) -> list[PolicyDoc]:
    """verify=True skips files that are not in the approved manifest (app.security.policy_manifest)."""
    from app.security.policy_manifest import is_approved

    current = [p for p in sorted(directory.glob("*.md")) if not verify or is_approved(p)]
    archived = [p for p in sorted((directory / "archive").glob("*.md")) if not verify or is_approved(p)]
    return [parse_policy(p, current=True) for p in current] + [parse_policy(p, current=False) for p in archived]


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
        self._bm25 = BM25(docs)

    def _embed(self, texts: list[str]) -> np.ndarray:
        vecs = np.asarray(list(self._model.embed(texts)), dtype="float32")
        return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)

    def search(self, query: str, k: int = 3, policy_type: str | None = None,
               mode: str | None = None) -> list[tuple[Chunk, float]]:
        """Top-k chunks with their dense cosine score (the relevance floor always uses that score).
        mode "dense" ranks by cosine; "hybrid" ranks by reciprocal-rank fusion of cosine and BM25."""
        mode = mode or get_settings().retrieval_mode
        q = self._embed([QUERY_PREFIX + query])
        scores, ids = self._index.search(q, len(self.chunks))  # tiny corpus: rank all, then filter
        dense = {int(i): float(s) for i, s in zip(ids[0], scores[0], strict=True) if i >= 0}
        order = sorted(dense, key=lambda i: -dense[i])
        if mode == "hybrid":
            lexical = self._bm25.scores(query)
            bm25_order = sorted(range(len(self.chunks)), key=lambda i: -lexical[i])
            rrf = {i: 0.0 for i in dense}
            for ranking in (order, bm25_order):
                for rank, i in enumerate(ranking):
                    rrf[i] += 1.0 / (RRF_K + rank + 1)
            order = sorted(rrf, key=lambda i: -rrf[i])
        hits = [(self.chunks[i], dense[i]) for i in order]
        if policy_type:
            hits = [h for h in hits if h[0].policy_type == policy_type]
        return hits[:k]


_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = frozenset("a an and are as at be but by can do does for from has have how i if in is it its my me "
                  "of on or so that the their them there this to was we what when where which who will with "
                  "you your".split())


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


class BM25:
    """Okapi BM25 (k1=1.5, b=0.75). Small enough to keep in-process instead of adding a dependency."""

    def __init__(self, docs: list[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(_tokens(d)) for d in docs]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lengths) / len(self.lengths)
        df = Counter(term for d in self.docs for term in d)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        terms = _tokens(query)
        out = []
        for d, length in zip(self.docs, self.lengths, strict=True):
            s = 0.0
            for t in terms:
                if t in d:
                    tf = d[t]
                    s += self.idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * length / self.avg))
            out.append(s)
        return out


_index: PolicyIndex | None = None
_lock = threading.Lock()


def get_index() -> PolicyIndex:
    global _index
    if _index is None:
        with _lock:
            if _index is None:
                chunks = [c for d in load_policies(verify=get_settings().guards_enabled) if d.current
                          for c in chunk_policy(d)]
                _index = PolicyIndex(chunks)
    return _index
