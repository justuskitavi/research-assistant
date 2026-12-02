"""Ingestion pipeline: acquire -> parse -> chunk -> embed -> store -> mark ready.

Runs in the worker. Every failure is recorded on the document (status=failed plus
error_message). For downloads, failure_landing_page_url is also set, so the user can
fetch the PDF manually and use the upload flow.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid

import pymupdf
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import CatalogPaper, DocumentOrigin, DocumentStatus
from app.ingestion.acquire import AcquireError, download_pdf
from app.ingestion.chunk import chunk_document
from app.ingestion.document import ParsedDocument
from app.ingestion.ocr import OcrError, run_ocr
from app.ingestion.parse_grobid import GrobidUnavailable, parse_with_grobid
from app.ingestion.parse_pymupdf import is_scanned, parse_with_pymupdf
from app.providers.embeddings import EmbeddingProvider
from app.repositories.owner_scoped import ChunkIn, ChunksRepo, DocumentsRepo, SectionIn
from app.settings import Settings
from app.storage import LocalStorage

log = logging.getLogger(__name__)


class PipelineError(Exception):
    def __init__(self, message: str, landing_page_url: str | None = None) -> None:
        super().__init__(message)
        self.landing_page_url = landing_page_url


def _pdf_info(data: bytes) -> tuple[int, bool]:
    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass:
                raise PipelineError("PDF is password-protected")
            return pdf.page_count, is_scanned(pdf)
    except PipelineError:
        raise
    except Exception as exc:
        raise PipelineError(f"file is not a readable PDF: {exc}") from exc


async def acquire_catalog_pdf(session: AsyncSession, paper: CatalogPaper, settings: Settings, transport=None) -> bytes:
    await session.refresh(paper, ["sources"])
    candidates = [paper.pdf_url] + [s.pdf_url for s in paper.sources if not s.deleted]
    landing_pages = [paper.landing_page_url] + [s.landing_page_url for s in paper.sources if not s.deleted]
    landing = next((u for u in landing_pages if u), None)
    # Landing pages last: they may expose <meta name="citation_pdf_url">.
    urls = list(dict.fromkeys(u for u in candidates + landing_pages if u))
    if not urls:
        raise PipelineError("no download link is known for this paper", landing)
    try:
        return (await download_pdf(urls, settings, transport=transport)).data
    except AcquireError as exc:
        where = (
            f" Download it manually from {landing} and upload it with POST /papers/upload."
            if landing
            else " Find the PDF manually and upload it with POST /papers/upload."
        )
        raise PipelineError(f"Could not download the PDF automatically ({exc}).{where}", landing) from exc


async def parse_pdf(data: bytes, settings: Settings, *, grobid_transport=None) -> ParsedDocument:
    page_count, scanned = await asyncio.to_thread(_pdf_info, data)
    if page_count == 0:
        raise PipelineError("PDF has no pages")
    if page_count > settings.max_pages:
        raise PipelineError(f"PDF has {page_count} pages; the limit is {settings.max_pages}")

    ocr_applied = False
    if scanned:
        if not settings.ocr_enabled:
            raise PipelineError("This PDF is a scanned image with no text layer, and OCR is disabled.")
        if page_count > settings.ocr_max_pages:
            raise PipelineError(
                f"This PDF is scanned and has {page_count} pages; OCR is limited to {settings.ocr_max_pages}."
            )
        try:
            data = await run_ocr(data, languages=settings.ocr_languages, timeout=settings.ocr_timeout_seconds)
        except OcrError as exc:
            raise PipelineError(f"This PDF is scanned and OCR failed: {exc}") from exc
        ocr_applied = True

    parsed: ParsedDocument | None = None
    if settings.grobid_url:
        try:
            parsed = await parse_with_grobid(
                data,
                page_count,
                base_url=settings.grobid_url,
                timeout=settings.grobid_timeout_seconds,
                transport=grobid_transport,
            )
            if parsed.text_chars < 200:  # GROBID sometimes returns an empty body
                log.info("GROBID returned little text; falling back to PyMuPDF")
                parsed = None
        except GrobidUnavailable as exc:
            log.warning("GROBID unavailable (%s); falling back to PyMuPDF", exc)
    if parsed is None:
        parsed = await asyncio.to_thread(parse_with_pymupdf, data)
    parsed.ocr_applied = ocr_applied
    if parsed.text_chars == 0:
        raise PipelineError("No extractable text was found in this PDF.")
    return parsed


async def process_document(
    session: AsyncSession,
    document_id: uuid.UUID,
    owner_id: uuid.UUID,
    *,
    settings: Settings,
    storage: LocalStorage,
    embedder: EmbeddingProvider,
    download_transport=None,
    grobid_transport=None,
) -> DocumentStatus | None:
    docs = DocumentsRepo(session, owner_id)
    doc = await docs.get(document_id)
    if doc is None:
        log.warning("document %s not found for owner %s", document_id, owner_id)
        return None
    if doc.status == DocumentStatus.ready:
        return doc.status  # idempotent re-delivery

    await docs.set_status(document_id, DocumentStatus.processing)
    await session.commit()

    try:
        # 1. acquire
        if doc.storage_key:
            data = await asyncio.to_thread(storage.read, doc.storage_key)
        elif doc.origin == DocumentOrigin.discovery and doc.catalog_paper_id:
            paper = await session.get(CatalogPaper, doc.catalog_paper_id)
            if paper is None:
                raise PipelineError("the catalog record for this paper no longer exists")
            data = await acquire_catalog_pdf(session, paper, settings, transport=download_transport)
            sha = hashlib.sha256(data).hexdigest()
            existing = await docs.get_by_sha256(sha)
            if existing is not None and existing.id != document_id:
                raise PipelineError(f"This file is already in your library as document {existing.id}.")
            key = await asyncio.to_thread(storage.put, owner_id, sha, data)
            try:
                await docs.set_status(document_id, DocumentStatus.processing, sha256=sha, storage_key=key)
                await session.commit()
            except IntegrityError as exc:  # raced with an upload of the same file
                await session.rollback()
                raise PipelineError("This file is already in your library.") from exc
        else:
            raise PipelineError("document has no file and no catalog source")

        # 2. parse
        parsed = await parse_pdf(data, settings, grobid_transport=grobid_transport)

        # 3. chunk
        drafts = chunk_document(
            parsed,
            target=settings.chunk_target_tokens,
            max_tokens=settings.chunk_max_tokens,
            overlap=settings.chunk_overlap_tokens,
        )
        if not drafts:
            raise PipelineError("No extractable text was found in this PDF.")

        # 4. embed (section heading prepended for retrieval context; stored text is raw)
        title = doc.title or parsed.title
        vectors = await embedder.embed_in_batches(
            [f"{d.section_heading}\n{d.text}" for d in drafts], settings.embedding_batch_size
        )

        # 5. store
        await ChunksRepo(session, owner_id).replace_document_content(
            document_id,
            sections=[SectionIn(s.heading, *s.pages) for s in parsed.sections],
            references=[(r.raw_text, r.doi) for r in parsed.references],
            chunks=[
                ChunkIn(d.chunk_index, d.section_heading, d.page_start, d.page_end, d.text, d.token_count, v)
                for d, v in zip(drafts, vectors, strict=True)
            ],
            embedding_model=embedder.model_name,
        )
        # 6. ready
        await docs.set_status(
            document_id,
            DocumentStatus.ready,
            title=title,
            abstract=doc.abstract or parsed.abstract,
            page_count=parsed.page_count,
            parser_used=parsed.parser,
            ocr_applied=parsed.ocr_applied,
            chunk_count=len(drafts),
        )
        await session.commit()
        log.info("document %s ready: %d chunks via %s", document_id, len(drafts), parsed.parser)
        return DocumentStatus.ready
    except PipelineError as exc:
        await session.rollback()
        await docs.set_status(
            document_id,
            DocumentStatus.failed,
            error_message=str(exc)[:2000],
            failure_landing_page_url=exc.landing_page_url,
        )
        await session.commit()
        log.info("document %s failed: %s", document_id, exc)
        return DocumentStatus.failed
    except Exception as exc:
        log.exception("document %s crashed", document_id)
        await session.rollback()
        await docs.set_status(
            document_id,
            DocumentStatus.failed,
            error_message=f"Internal processing error ({type(exc).__name__}). Please retry later.",
        )
        await session.commit()
        return DocumentStatus.failed
