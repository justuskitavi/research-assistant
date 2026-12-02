"""Catalog upsert with deduplication and merging.

Matching order for an incoming record:
  1. same (source, source_record_id) -> update that record
  2. same DOI                         -> merge into that paper
  3. same normalized title + first author family name + year -> merge
     (only when all three are present, and only when the DOIs don't conflict)
  4. otherwise                        -> new catalog paper

Every source keeps its own catalog_sources row, so all source URLs survive a merge.
Merging fills gaps and never discards data. The exception is the paper's primary
source: when it re-sends its record, its new values win.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog import normalize as N
from app.db.models import CatalogPaper, CatalogSource, DocumentType
from app.providers.embeddings import EmbeddingProvider
from app.sources.base import NormalizedRecord

log = logging.getLogger(__name__)


def embedding_text(paper: CatalogPaper) -> str:
    return f"{paper.title}\n\n{paper.abstract or ''}".strip()


def dedup_key(rec: NormalizedRecord) -> tuple[str, str, int] | None:
    title = N.normalize_title(rec.title) if rec.title else ""
    author = N.author_family_name(rec.authors[0].name) if rec.authors else None
    if not title or not author or rec.year is None:
        return None
    return title, author, rec.year


def _is_local(country_code: str | None, local_countries: Iterable[str]) -> bool:
    return bool(country_code) and country_code.upper() in {c.upper() for c in local_countries}


async def _find_existing_paper(session: AsyncSession, rec: NormalizedRecord) -> CatalogPaper | None:
    if rec.doi:
        paper = (await session.execute(select(CatalogPaper).where(CatalogPaper.doi == rec.doi))).scalar_one_or_none()
        if paper:
            return paper
    key = dedup_key(rec)
    if key is None:
        return None
    title, author, year = key
    candidates = (
        (
            await session.execute(
                select(CatalogPaper).where(
                    CatalogPaper.title_normalized == title,
                    CatalogPaper.first_author_normalized == author,
                    CatalogPaper.year == year,
                )
            )
        )
        .scalars()
        .all()
    )
    for paper in candidates:
        if rec.doi and paper.doi and paper.doi != rec.doi:
            continue  # different DOIs -> genuinely different works (e.g. thesis vs article)
        return paper
    return None


def _apply(paper: CatalogPaper, rec: NormalizedRecord, *, overwrite: bool, local_countries) -> None:
    """Merge a record into a paper. overwrite=True for the paper's primary source."""
    old_text = (paper.title, paper.abstract)

    def take(attr: str, value) -> None:
        if value in (None, "", []):
            return
        current = getattr(paper, attr)
        if overwrite or current in (None, "", []):
            setattr(paper, attr, value)

    take("title", rec.title)
    if rec.authors and (overwrite or not paper.authors):
        paper.authors = [a.model_dump() for a in rec.authors]
    # Prefer the longer abstract when merging (truncated abstracts are common).
    if rec.abstract and (overwrite or not paper.abstract or len(rec.abstract) > len(paper.abstract)):
        paper.abstract = rec.abstract
    take("year", rec.year)
    take("institution", rec.institution)
    take("department", rec.department)
    take("country_code", rec.country_code)
    if rec.document_type != DocumentType.other and (overwrite or paper.document_type in (None, DocumentType.other)):
        paper.document_type = rec.document_type
    if rec.keywords:
        merged = list(paper.keywords or [])
        lower = {k.lower() for k in merged}
        merged += [k for k in rec.keywords if k.lower() not in lower]
        paper.keywords = merged
    take("language", rec.language)
    take("license", rec.license)
    if rec.doi and not paper.doi:
        paper.doi = rec.doi
    take("handle", rec.handle)
    take("landing_page_url", rec.landing_page_url)
    take("pdf_url", rec.pdf_url)

    # Derived fields
    paper.title_normalized = N.normalize_title(paper.title)
    first = paper.authors[0]["name"] if paper.authors else None
    paper.first_author_normalized = N.author_family_name(first) if first else None
    paper.institution_normalized = N.institution_key(paper.institution)
    paper.keywords_text = "; ".join(paper.keywords) if paper.keywords else None
    paper.is_local = bool(paper.is_local) or _is_local(rec.country_code, local_countries)
    paper.is_active = True
    if (paper.title, paper.abstract) != old_text:
        paper.embedding = None  # re-embed later
        paper.embedding_model = None


async def upsert_record(
    session: AsyncSession, rec: NormalizedRecord, *, local_countries: Iterable[str]
) -> CatalogPaper | None:
    """Insert or merge one record. Caller commits."""
    local_countries = list(local_countries)
    src = (
        await session.execute(
            select(CatalogSource).where(
                CatalogSource.source == rec.source,
                CatalogSource.source_record_id == rec.source_record_id,
            )
        )
    ).scalar_one_or_none()

    if rec.deleted:
        if src is not None:
            src.deleted = True
            src.datestamp = rec.datestamp or src.datestamp
            paper = await session.get(CatalogPaper, src.catalog_paper_id)
            await session.refresh(paper, ["sources"])
            if paper and all(s.deleted for s in paper.sources):
                paper.is_active = False
            return paper
        return None

    if src is not None:
        paper = await session.get(CatalogPaper, src.catalog_paper_id)
        assert paper is not None
        overwrite = (paper.source, paper.source_record_id) == (rec.source, rec.source_record_id)
    else:
        paper = await _find_existing_paper(session, rec)
        overwrite = False
        if paper is None:
            paper = CatalogPaper(
                title=rec.title,
                title_normalized="",
                authors=[],
                keywords=[],
                source=rec.source,
                source_record_id=rec.source_record_id,
                document_type=DocumentType.other,
                is_local=False,
            )
            session.add(paper)
            overwrite = True
        src = CatalogSource(source=rec.source, source_record_id=rec.source_record_id, paper=paper)
        session.add(src)

    _apply(paper, rec, overwrite=overwrite, local_countries=local_countries)
    src.landing_page_url = rec.landing_page_url
    src.pdf_url = rec.pdf_url
    src.license = rec.license
    src.raw = rec.raw
    src.datestamp = rec.datestamp
    src.deleted = False
    await session.flush()
    return paper


async def embed_pending(
    session: AsyncSession, provider: EmbeddingProvider, *, limit: int = 256, batch_size: int = 32
) -> int:
    """Embed title+abstract for catalog papers that have no embedding yet. Caller commits."""
    papers = (
        (
            await session.execute(
                select(CatalogPaper)
                .where(CatalogPaper.embedding.is_(None), CatalogPaper.is_active.is_(True))
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if not papers:
        return 0
    vectors = await provider.embed_in_batches([embedding_text(p) for p in papers], batch_size)
    for paper, vec in zip(papers, vectors, strict=True):
        paper.embedding = vec
        paper.embedding_model = provider.model_name
    await session.flush()
    return len(papers)
