"""Library endpoints: upload, ingest-from-discovery, status, list."""

from __future__ import annotations

import asyncio
import hashlib
import uuid

import pymupdf
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_http_client
from app.api.schemas import DocumentOut, IngestRequest, IngestResponse, LibraryResponse
from app.auth import current_user
from app.catalog.service import upsert_record
from app.db.models import CatalogPaper, CatalogSource, Document, DocumentOrigin, DocumentStatus, User
from app.db.session import get_session
from app.repositories.owner_scoped import DocumentsRepo
from app.settings import get_settings
from app.sources.http import PoliteClient
from app.sources.registry import get_live_connector
from app.storage import LocalStorage, get_storage
from app.worker.dispatch import Dispatcher, get_dispatcher

router = APIRouter(prefix="/papers", tags=["papers"])

READ_CHUNK = 1024 * 1024


def _out(doc: Document, duplicate: bool = False, code: int = status.HTTP_202_ACCEPTED) -> JSONResponse:
    body = IngestResponse(document=DocumentOut.model_validate(doc), duplicate=duplicate)
    return JSONResponse(body.model_dump(mode="json"), status_code=code)


async def _requeue_if_failed(
    repo: DocumentsRepo, doc: Document, session: AsyncSession, dispatcher: Dispatcher
) -> Document:
    """Re-submitting a failed paper retries it; anything else is returned as-is."""
    if doc.status == DocumentStatus.failed:
        await repo.set_status(doc.id, DocumentStatus.queued)
        await session.commit()
        dispatcher.enqueue_ingest(doc.id, repo.owner_id)
        doc = await repo.get(doc.id)
    return doc


def _inspect_pdf(data: bytes) -> int:
    """Return the page count, or raise ValueError if the file isn't a usable PDF."""
    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass:
                raise ValueError("PDF is password-protected")
            return pdf.page_count
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"not a readable PDF: {exc}") from exc


@router.post("/upload", response_model=IngestResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_paper(
    file: UploadFile = File(...),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    storage: LocalStorage = Depends(get_storage),
    dispatcher: Dispatcher = Depends(get_dispatcher),
):
    settings = get_settings()
    buf = bytearray()
    while chunk := await file.read(READ_CHUNK):
        buf.extend(chunk)
        if len(buf) > settings.max_upload_bytes:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"file exceeds {settings.max_upload_mb} MB limit")
    data = bytes(buf)
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "only PDF files are accepted")
    try:
        pages = await asyncio.to_thread(_inspect_pdf, data)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    if pages > settings.max_pages:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, f"PDF has {pages} pages; the limit is {settings.max_pages}"
        )
    if pages == 0:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "PDF has no pages")

    sha = hashlib.sha256(data).hexdigest()
    repo = DocumentsRepo(session, user.id)
    existing = await repo.get_by_sha256(sha)
    if existing is not None:
        doc = await _requeue_if_failed(repo, existing, session, dispatcher)
        return _out(doc, duplicate=True, code=status.HTTP_200_OK)

    key = await asyncio.to_thread(storage.put, user.id, sha, data)
    try:
        doc = await repo.create(
            origin=DocumentOrigin.upload,
            sha256=sha,
            storage_key=key,
            original_filename=(file.filename or "")[:255] or None,
            title=None,
            page_count=pages,
            status=DocumentStatus.queued,
        )
        await session.commit()
        doc = await repo.get(doc.id)
    except IntegrityError:  # concurrent upload of the same file
        await session.rollback()
        doc = await repo.get_by_sha256(sha)
        return _out(doc, duplicate=True, code=status.HTTP_200_OK)
    dispatcher.enqueue_ingest(doc.id, user.id)
    return _out(doc)


async def _resolve_catalog_paper(req: IngestRequest, session: AsyncSession, client: PoliteClient) -> CatalogPaper:
    if req.catalog_paper_id:
        paper = await session.get(CatalogPaper, req.catalog_paper_id)
        if paper is None or not paper.is_active:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "catalog paper not found")
        return paper

    # A live search result: if we've seen it, use the catalog copy. Otherwise re-fetch it
    # from the source. Client-supplied URLs are never trusted (SSRF).
    src = (
        await session.execute(
            select(CatalogSource).where(
                CatalogSource.source == req.source, CatalogSource.source_record_id == req.source_record_id
            )
        )
    ).scalar_one_or_none()
    if src is not None:
        return await session.get(CatalogPaper, src.catalog_paper_id)
    connector = get_live_connector(client, req.source)
    if connector is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown source {req.source!r}")
    try:
        record = await connector.fetch_record(req.source_record_id)
    except Exception as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"{req.source} lookup failed: {exc}") from exc
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found at source")
    paper = await upsert_record(session, record, local_countries=get_settings().local_country_codes)
    await session.commit()
    return paper


@router.post("/ingest", response_model=IngestResponse, status_code=status.HTTP_202_ACCEPTED)
async def ingest_paper(
    req: IngestRequest,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    client: PoliteClient = Depends(get_http_client),
    dispatcher: Dispatcher = Depends(get_dispatcher),
):
    """Add a discovery result to the user's library. The PDF is fetched in the background."""
    paper = await _resolve_catalog_paper(req, session, client)
    repo = DocumentsRepo(session, user.id)
    existing = await repo.get_by_catalog_paper(paper.id)
    if existing is not None:
        doc = await _requeue_if_failed(repo, existing, session, dispatcher)
        return _out(doc, duplicate=True, code=status.HTTP_200_OK)
    try:
        doc = await repo.create(
            origin=DocumentOrigin.discovery,
            catalog_paper_id=paper.id,
            title=paper.title,
            abstract=paper.abstract,
            license=paper.license,
            status=DocumentStatus.queued,
        )
        await session.commit()
        doc = await repo.get(doc.id)
    except IntegrityError:
        await session.rollback()
        doc = await repo.get_by_catalog_paper(paper.id)
        return _out(doc, duplicate=True, code=status.HTTP_200_OK)
    dispatcher.enqueue_ingest(doc.id, user.id)
    return _out(doc)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_paper(
    document_id: uuid.UUID,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    doc = await DocumentsRepo(session, user.id).get(document_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "paper not found")
    return DocumentOut.model_validate(doc)


@router.get("", response_model=LibraryResponse)
async def list_papers(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    docs, total = await DocumentsRepo(session, user.id).list(limit=limit, offset=offset)
    return LibraryResponse(items=[DocumentOut.model_validate(d) for d in docs], total=total)
