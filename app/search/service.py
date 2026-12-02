"""Discovery search: hybrid catalog retrieval + live international sources, merged.

1. The catalog is searched twice, once for local papers and once for non-local, so
   local results are never crowded out of the candidate pool.
2. Live sources (OpenAlex, Semantic Scholar, arXiv) run in parallel, each with a
   timeout. A failing source is reported in `sources_failed` and the search continues.
3. Live results are deduplicated against the catalog and each other (DOI, then
   title + first author + year). A duplicate adds its source to the existing result.
4. Live results with a local country (e.g. OpenAlex KE affiliations) join the local group.
5. Groups are paginated independently. `combined_top` applies LOCAL_BOOST to a merged list.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    IngestRef,
    PaperResult,
    ResultGroup,
    SearchRequest,
    SearchResponse,
    SourceFailure,
    SourceRef,
)
from app.catalog import normalize as N
from app.db.models import CatalogPaper
from app.providers.embeddings import EmbeddingProvider
from app.repositories.catalog_repo import CatalogFilters, hybrid_search
from app.settings import Settings
from app.sources.base import NormalizedRecord, SearchFilters, SourceConnector

log = logging.getLogger(__name__)


@dataclass
class LiveOutcome:
    results: dict[str, list[NormalizedRecord]]
    failed: list[SourceFailure]


async def run_live_search(
    connectors: list[SourceConnector], query: str, filters: SearchFilters, *, limit: int, timeout: float
) -> LiveOutcome:
    async def one(conn: SourceConnector):
        return await asyncio.wait_for(conn.search(query, filters=filters, limit=limit), timeout)

    outcomes = await asyncio.gather(*(one(c) for c in connectors), return_exceptions=True)
    results: dict[str, list[NormalizedRecord]] = {}
    failed: list[SourceFailure] = []
    for conn, out in zip(connectors, outcomes, strict=True):
        if isinstance(out, BaseException):
            reason = "timeout" if isinstance(out, TimeoutError) else f"{type(out).__name__}: {out}"
            log.warning("live source %s failed: %s", conn.name, reason)
            failed.append(SourceFailure(source=conn.name, reason=reason[:300]))
        else:
            results[conn.name] = out
    return LiveOutcome(results=results, failed=failed)


def _from_paper(paper: CatalogPaper, score: float) -> PaperResult:
    return PaperResult(
        catalog_paper_id=paper.id,
        source=paper.source,
        sources=[
            SourceRef(
                source=s.source,
                source_record_id=s.source_record_id,
                landing_page_url=s.landing_page_url,
                pdf_url=s.pdf_url,
            )
            for s in paper.sources
            if not s.deleted
        ],
        title=paper.title,
        authors=[a.get("name", "") for a in paper.authors or []],
        abstract=paper.abstract,
        year=paper.year,
        institution=paper.institution,
        department=paper.department,
        country_code=paper.country_code,
        is_local=paper.is_local,
        document_type=paper.document_type,
        keywords=list(paper.keywords or []),
        language=paper.language,
        license=paper.license,
        doi=paper.doi,
        handle=paper.handle,
        landing_page_url=paper.landing_page_url,
        pdf_url=paper.pdf_url,
        score=score,
        ingest_ref=IngestRef(catalog_paper_id=paper.id),
    )


def _from_record(rec: NormalizedRecord, score: float, local_countries: list[str]) -> PaperResult:
    is_local = bool(rec.country_code) and rec.country_code.upper() in {c.upper() for c in local_countries}
    return PaperResult(
        catalog_paper_id=None,
        source=rec.source,
        sources=[
            SourceRef(
                source=rec.source,
                source_record_id=rec.source_record_id,
                landing_page_url=rec.landing_page_url,
                pdf_url=rec.pdf_url,
            )
        ],
        title=rec.title,
        authors=[a.name for a in rec.authors],
        abstract=rec.abstract,
        year=rec.year,
        institution=rec.institution,
        department=rec.department,
        country_code=rec.country_code,
        is_local=is_local,
        document_type=rec.document_type,
        keywords=rec.keywords,
        language=rec.language,
        license=rec.license,
        doi=rec.doi,
        handle=rec.handle,
        landing_page_url=rec.landing_page_url,
        pdf_url=rec.pdf_url,
        score=score,
        ingest_ref=IngestRef(source=rec.source, source_record_id=rec.source_record_id),
    )


def _keys(item: PaperResult) -> list:
    keys: list = []
    if item.doi:
        keys.append(("doi", item.doi))
    title = N.normalize_title(item.title)
    author = N.author_family_name(item.authors[0]) if item.authors else None
    if title and author and item.year:
        keys.append(("tay", title, author, item.year))
    return keys


def _paginate(items: list[PaperResult], page: int, size: int) -> ResultGroup:
    start = (page - 1) * size
    return ResultGroup(
        items=items[start : start + size],
        page=page,
        page_size=size,
        total=len(items),
        has_more=start + size < len(items),
    )


def _matches_filters(rec: NormalizedRecord, f: CatalogFilters) -> bool:
    if f.year_from and (rec.year is None or rec.year < f.year_from):
        return False
    if f.year_to and (rec.year is None or rec.year > f.year_to):
        return False
    if f.document_types and rec.document_type not in f.document_types:
        return False
    if f.language and rec.language and rec.language != f.language:
        return False
    if f.kenya_only and rec.country_code != "KE":
        return False
    if f.institutions:
        wanted = {N.institution_key(N.normalize_institution(i)) for i in f.institutions}
        if N.institution_key(rec.institution) not in wanted:
            return False
    return True


async def search(
    session: AsyncSession,
    req: SearchRequest,
    *,
    settings: Settings,
    embedder: EmbeddingProvider | None,
    live_connectors: list[SourceConnector],
) -> SearchResponse:
    f = req.filters
    cat_filters = CatalogFilters(
        year_from=f.year_from,
        year_to=f.year_to,
        document_types=f.document_types,
        institutions=f.institutions,
        language=f.language,
        kenya_only=f.kenya_only,
    )
    live_filters = SearchFilters(
        year_from=f.year_from, year_to=f.year_to, document_types=f.document_types, kenya_only=f.kenya_only
    )
    connectors = live_connectors if req.include_live else []
    live_task = asyncio.create_task(
        run_live_search(
            connectors,
            req.query,
            live_filters,
            limit=settings.live_search_per_source_limit,
            timeout=settings.live_search_timeout_seconds,
        )
    )

    try:
        query_vec = await embedder.embed_query(req.query) if embedder else None
    except Exception:  # degrade to full-text only
        log.exception("query embedding failed; using full-text search only")
        query_vec = None

    common = dict(
        query=req.query,
        query_embedding=query_vec,
        filters=cat_filters,
        pool=settings.search_candidate_pool,
        rrf_k=settings.rrf_k,
        min_vector_similarity=settings.search_min_vector_similarity,
    )
    try:
        local_hits = await hybrid_search(session, is_local=True, **common)
        intl_hits = [] if f.kenya_only else await hybrid_search(session, is_local=False, **common)
    except BaseException:
        live_task.cancel()
        raise
    live = await live_task

    local = [_from_paper(p, s) for p, s in local_hits]
    intl = [_from_paper(p, s) for p, s in intl_hits]

    seen: dict = {}
    for item in local + intl:
        for k in _keys(item):
            seen.setdefault(k, item)

    k = settings.rrf_k
    for source_name, records in live.results.items():
        for rank, rec in enumerate(records, start=1):
            if not _matches_filters(rec, cat_filters):
                continue
            item = _from_record(rec, 1.0 / (k + rank), settings.local_country_codes)
            existing = next((seen[key] for key in _keys(item) if key in seen), None)
            if existing is not None:
                if all(s.source != source_name for s in existing.sources):
                    existing.sources.append(item.sources[0])
                existing.score += item.score  # agreement across sources is a relevance signal
                existing.pdf_url = existing.pdf_url or item.pdf_url
                continue
            for key in _keys(item):
                seen[key] = item
            (local if item.is_local else intl).append(item)

    local.sort(key=lambda r: r.score, reverse=True)
    intl.sort(key=lambda r: r.score, reverse=True)
    combined = sorted(
        local + intl,
        key=lambda r: r.score * (settings.local_boost if r.is_local else 1.0),
        reverse=True,
    )[: req.page_size]

    return SearchResponse(
        query=req.query,
        local=_paginate(local, req.page, req.page_size),
        international=_paginate(intl, req.page, req.page_size),
        combined_top=combined,
        sources_queried=["catalog"] + [c.name for c in connectors],
        sources_failed=live.failed,
    )
