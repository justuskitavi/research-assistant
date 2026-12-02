"""Rerankers for retrieved chunks.

- `cross-encoder`: a sentence-transformers CrossEncoder (needs the local-models extra).
- `lexical` (default): blends vector similarity with query-term coverage. No model needed.
- `none`: keeps vector order.
"""

from __future__ import annotations

import asyncio
import math
import re
from abc import ABC, abstractmethod
from functools import lru_cache

from app.repositories.owner_scoped import ChunkHit
from app.settings import Settings, get_settings

_TOKEN = re.compile(r"[a-z0-9]{3,}")
_STOP = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "what",
    "which",
    "are",
    "was",
    "were",
    "how",
    "does",
    "did",
    "into",
    "about",
    "their",
    "there",
    "have",
    "has",
}


class Reranker(ABC):
    @abstractmethod
    async def rerank(self, query: str, hits: list[ChunkHit]) -> list[tuple[ChunkHit, float]]: ...


class NoopReranker(Reranker):
    async def rerank(self, query, hits):
        return [(h, h.similarity) for h in hits]


class LexicalReranker(Reranker):
    def __init__(self, vector_weight: float = 0.6) -> None:
        self.w = vector_weight

    async def rerank(self, query, hits):
        terms = {t for t in _TOKEN.findall(query.lower()) if t not in _STOP}
        scored = []
        for h in hits:
            words = set(_TOKEN.findall(h.chunk.text.lower()))
            coverage = len(terms & words) / len(terms) if terms else 0.0
            scored.append((h, self.w * h.similarity + (1 - self.w) * coverage))
        return sorted(scored, key=lambda t: t[1], reverse=True)


class CrossEncoderReranker(Reranker):
    def __init__(self, model_name: str) -> None:
        from sentence_transformers import CrossEncoder

        self.model = CrossEncoder(model_name)

    async def rerank(self, query, hits):
        if not hits:
            return []
        pairs = [(query, h.chunk.text) for h in hits]
        logits = await asyncio.to_thread(self.model.predict, pairs)
        scores = [1 / (1 + math.exp(-float(x))) for x in logits]
        return sorted(zip(hits, scores, strict=True), key=lambda t: t[1], reverse=True)


def build_reranker(settings: Settings) -> Reranker:
    if settings.reranker == "cross-encoder":
        return CrossEncoderReranker(settings.reranker_model)
    if settings.reranker == "lexical":
        return LexicalReranker()
    return NoopReranker()


@lru_cache
def get_reranker() -> Reranker:
    return build_reranker(get_settings())
