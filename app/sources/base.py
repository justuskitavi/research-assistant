"""SourceConnector interface and the normalized paper record.

A connector can support bulk harvesting into the local catalog (`harvest`), live search
at query time (`search`), or both. To add a source: subclass SourceConnector, implement
what it supports, and register it in app/sources/registry.py. Nothing else changes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.db.models import DocumentType


class Author(BaseModel):
    name: str
    affiliation: str | None = None


class NormalizedRecord(BaseModel):
    """Source-independent paper metadata. Mirrors the catalog_papers columns."""

    source: str
    source_record_id: str
    title: str
    authors: list[Author] = Field(default_factory=list)
    abstract: str | None = None
    year: int | None = None
    institution: str | None = None
    department: str | None = None
    country_code: str | None = None
    document_type: DocumentType = DocumentType.other
    keywords: list[str] = Field(default_factory=list)
    language: str | None = None
    license: str | None = None
    doi: str | None = None
    handle: str | None = None
    landing_page_url: str | None = None
    pdf_url: str | None = None
    datestamp: datetime | None = None
    deleted: bool = False
    raw: dict[str, Any] = Field(default_factory=dict)


@dataclass
class HarvestPage:
    """One page of harvested records plus the state needed to resume after it."""

    records: list[NormalizedRecord]
    resumption_token: str | None = None  # None -> this was the last page
    response_date: str | None = None  # server time, used as next incremental `from`


@dataclass
class SearchFilters:
    year_from: int | None = None
    year_to: int | None = None
    document_types: list[DocumentType] = field(default_factory=list)
    kenya_only: bool = False


class SourceConnector:
    """Base class for discovery sources. Implement `harvest` and/or `search` (both optional)."""

    name: str = "base"
    supports_harvest: bool = False
    supports_search: bool = False
    # Whether a stored resumption token stays valid across runs (OAI-PMH: yes, until it
    # expires; API cursors: assume not, so restart from scratch after a failure).
    resumable: bool = True

    async def harvest(
        self,
        *,
        from_date: str | None = None,
        resumption_token: str | None = None,
    ) -> AsyncIterator[HarvestPage]:
        """Yield pages of records changed since `from_date` (incremental harvest)."""
        raise NotImplementedError
        yield  # pragma: no cover  (makes this an async generator for type checkers)

    async def search(self, query: str, *, filters: SearchFilters, limit: int) -> list[NormalizedRecord]:
        """Live search, used at query time."""
        raise NotImplementedError

    async def fetch_record(self, source_record_id: str) -> NormalizedRecord | None:
        """Re-fetch one record by id (used when a user selects a live search result)."""
        raise NotImplementedError
