"""Request/response schemas for the HTTP API."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.models import DocumentOrigin, DocumentStatus, DocumentType

# ---------------------------------------------------------------- search


class SearchFiltersIn(BaseModel):
    year_from: int | None = None
    year_to: int | None = None
    document_types: list[DocumentType] = Field(default_factory=list)
    institutions: list[str] = Field(default_factory=list)
    language: str | None = None
    kenya_only: bool = False


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    filters: SearchFiltersIn = Field(default_factory=SearchFiltersIn)
    page: int = Field(1, ge=1)
    page_size: int = Field(10, ge=1, le=50)
    include_live: bool = True


class SourceRef(BaseModel):
    source: str
    source_record_id: str
    landing_page_url: str | None = None
    pdf_url: str | None = None


class IngestRef(BaseModel):
    """What to send to POST /papers/ingest to ingest this result."""

    catalog_paper_id: uuid.UUID | None = None
    source: str | None = None
    source_record_id: str | None = None


class PaperResult(BaseModel):
    catalog_paper_id: uuid.UUID | None
    source: str
    sources: list[SourceRef]
    title: str
    authors: list[str]
    abstract: str | None
    year: int | None
    institution: str | None
    department: str | None
    country_code: str | None
    is_local: bool
    document_type: DocumentType
    keywords: list[str]
    language: str | None
    license: str | None
    doi: str | None
    handle: str | None
    landing_page_url: str | None
    pdf_url: str | None
    score: float
    ingest_ref: IngestRef


class ResultGroup(BaseModel):
    items: list[PaperResult]
    page: int
    page_size: int
    total: int  # size of the ranked candidate pool for this group (not an exact global count)
    has_more: bool


class SourceFailure(BaseModel):
    source: str
    reason: str


class SearchResponse(BaseModel):
    query: str
    local: ResultGroup
    international: ResultGroup
    # Single list of both groups with the local boost applied, for UIs that show one list.
    combined_top: list[PaperResult]
    sources_queried: list[str]
    sources_failed: list[SourceFailure]


# ---------------------------------------------------------------- papers


class IngestRequest(BaseModel):
    catalog_paper_id: uuid.UUID | None = None
    source: str | None = None
    source_record_id: str | None = None

    @model_validator(mode="after")
    def _one_ref(self):
        has_live = bool(self.source and self.source_record_id)
        if bool(self.catalog_paper_id) == has_live:
            raise ValueError("provide either catalog_paper_id, or source + source_record_id")
        return self


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: DocumentStatus
    origin: DocumentOrigin
    title: str | None
    abstract: str | None = None
    error_message: str | None
    failure_landing_page_url: str | None
    catalog_paper_id: uuid.UUID | None
    original_filename: str | None
    page_count: int | None
    parser_used: str | None
    ocr_applied: bool
    license: str | None
    chunk_count: int
    sha256: str | None
    created_at: datetime
    updated_at: datetime


class IngestResponse(BaseModel):
    document: DocumentOut
    duplicate: bool = False  # true if this file/paper was already in the user's library


class LibraryResponse(BaseModel):
    items: list[DocumentOut]
    total: int


# ---------------------------------------------------------------- ask


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    paper_ids: list[uuid.UUID] | None = None


class Citation(BaseModel):
    index: int
    document_id: uuid.UUID
    title: str | None
    section: str | None
    page_start: int | None
    page_end: int | None
    chunk_id: uuid.UUID
    snippet: str


class AskResponse(BaseModel):
    answer: str
    answered: bool  # false when nothing relevant was found (no LLM call was made)
    citations: list[Citation]
