"""Shared FastAPI dependencies (overridable in tests)."""

from __future__ import annotations

from fastapi import Request

from app.providers.embeddings import EmbeddingProvider, get_embedding_provider
from app.sources.base import SourceConnector
from app.sources.http import PoliteClient
from app.sources.registry import build_live_connectors


def get_http_client(request: Request) -> PoliteClient:
    return request.app.state.http


def get_live_connectors(request: Request) -> list[SourceConnector]:
    return build_live_connectors(request.app.state.http)


def get_embedder() -> EmbeddingProvider:
    return get_embedding_provider()
