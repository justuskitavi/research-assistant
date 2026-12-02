"""Pluggable embedding providers.

Selected by EMBEDDING_PROVIDER:
- `sentence-transformers` (default): local model, e.g. BAAI/bge-small-en-v1.5 (384-dim).
- `openai-compatible`: any hosted API exposing POST {base}/embeddings with
  {"model", "input"} -> {"data": [{"embedding": [...]}, ...]} (the OpenAI request
  shape, which several providers also accept). Check your provider's docs.
- `hash`: deterministic feature hashing, no model download. Tests and offline dev only;
  its quality is far below a real model.

The vector dimension (EMBEDDING_DIM) must match the model. It is fixed in the database
schema, so changing it requires a migration plus `scripts/reembed.py`.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
from abc import ABC, abstractmethod
from functools import lru_cache

import httpx

from app.settings import Settings, get_settings


class EmbeddingProvider(ABC):
    model_name: str
    dim: int

    @abstractmethod
    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]

    async def embed_in_batches(self, texts: list[str], batch_size: int) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            out.extend(await self.embed_documents(texts[i : i + batch_size]))
        return out

    def _check_dim(self, vectors: list[list[float]]) -> list[list[float]]:
        for v in vectors:
            if len(v) != self.dim:
                raise ValueError(f"{self.model_name} returned {len(v)}-dim vectors but EMBEDDING_DIM={self.dim}")
        return vectors


class HashEmbeddingProvider(EmbeddingProvider):
    """Bag-of-words feature hashing with L2 normalisation (tests/offline only)."""

    _TOKEN = re.compile(r"[a-z0-9]+")

    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.model_name = f"hash-{dim}"

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = self._TOKEN.findall(text.lower())
        for tok in tokens:
            # crude stemming so "yields"/"yield" collide
            tok = tok[:-1] if len(tok) > 4 and tok.endswith("s") else tok
            h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
            vec[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]


class SentenceTransformerProvider(EmbeddingProvider):
    def __init__(self, model_name: str, dim: int) -> None:
        from sentence_transformers import SentenceTransformer  # optional dependency

        self.model_name = model_name
        self.dim = dim
        self._model = SentenceTransformer(model_name)

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors = await asyncio.to_thread(self._model.encode, texts, normalize_embeddings=True, convert_to_numpy=True)
        return self._check_dim([v.tolist() for v in vectors])

    async def embed_query(self, text: str) -> list[float]:
        # BGE models recommend an instruction prefix for short queries.
        if "bge" in self.model_name.lower():
            text = f"Represent this sentence for searching relevant passages: {text}"
        return (await self.embed_documents([text]))[0]


class OpenAICompatibleProvider(EmbeddingProvider):
    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        model_name: str,
        dim: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self.dim = dim
        self._transport = transport

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=60, transport=self._transport) as client:
            resp = await client.post(
                f"{self.base_url}/embeddings",
                json={"model": self.model_name, "input": texts},
                headers=headers,
            )
            resp.raise_for_status()
            data = sorted(resp.json()["data"], key=lambda d: d.get("index", 0))
        return self._check_dim([d["embedding"] for d in data])


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider == "hash":
        return HashEmbeddingProvider(settings.embedding_dim)
    if settings.embedding_provider == "sentence-transformers":
        return SentenceTransformerProvider(settings.embedding_model, settings.embedding_dim)
    if settings.embedding_provider == "openai-compatible":
        if not settings.embedding_api_base_url:
            raise ValueError("EMBEDDING_API_BASE_URL is required for openai-compatible embeddings")
        return OpenAICompatibleProvider(
            settings.embedding_api_base_url,
            settings.embedding_api_key,
            settings.embedding_model,
            settings.embedding_dim,
        )
    raise ValueError(f"unknown embedding provider {settings.embedding_provider!r}")


@lru_cache
def get_embedding_provider() -> EmbeddingProvider:
    return build_embedding_provider(get_settings())
