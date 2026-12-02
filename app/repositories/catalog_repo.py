"""Catalog data access: hybrid (full-text + vector) retrieval over catalog_papers.

The catalog is public discovery metadata, so it is not owner-scoped.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import Select, and_, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog import normalize as N
from app.db.models import CatalogPaper, DocumentType


@dataclass
class CatalogFilters:
    year_from: int | None = None
    year_to: int | None = None
    document_types: list[DocumentType] = field(default_factory=list)
    institutions: list[str] = field(default_factory=list)
    language: str | None = None
    kenya_only: bool = False


def _where(filters: CatalogFilters, *, is_local: bool | None):
    conds = [CatalogPaper.is_active.is_(True)]
    if is_local is not None:
        conds.append(CatalogPaper.is_local.is_(is_local))
    if filters.kenya_only:
        conds.append(CatalogPaper.country_code == "KE")
    if filters.year_from is not None:
        conds.append(CatalogPaper.year >= filters.year_from)
    if filters.year_to is not None:
        conds.append(CatalogPaper.year <= filters.year_to)
    if filters.document_types:
        conds.append(CatalogPaper.document_type.in_(filters.document_types))
    if filters.institutions:
        keys = [k for k in (N.institution_key(N.normalize_institution(i)) for i in filters.institutions) if k]
        conds.append(CatalogPaper.institution_normalized.in_(keys))
    if filters.language:
        conds.append(CatalogPaper.language == filters.language)
    return and_(*conds)


async def hybrid_search(
    session: AsyncSession,
    *,
    query: str,
    query_embedding: list[float] | None,
    filters: CatalogFilters,
    is_local: bool | None,
    pool: int,
    rrf_k: int,
    min_vector_similarity: float,
) -> list[tuple[CatalogPaper, float]]:
    """Reciprocal Rank Fusion of Postgres full-text rank and cosine similarity."""
    where = _where(filters, is_local=is_local)
    tsq = func.websearch_to_tsquery("english", query)

    fts_stmt: Select = (
        select(CatalogPaper.id)
        .where(where, CatalogPaper.search_tsv.op("@@")(tsq))
        .order_by(func.ts_rank_cd(CatalogPaper.search_tsv, tsq).desc())
        .limit(pool)
    )
    fts_ids = list((await session.execute(fts_stmt)).scalars())

    vec_ids: list[uuid.UUID] = []
    if query_embedding is not None:
        # With filters, a plain HNSW scan can return fewer than `pool` rows; pgvector
        # >= 0.8 iterative scans keep searching until the LIMIT is satisfied.
        await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        distance = CatalogPaper.embedding.cosine_distance(query_embedding)
        vec_stmt = (
            select(CatalogPaper.id)
            .where(where, CatalogPaper.embedding.is_not(None), distance <= 1 - min_vector_similarity)
            .order_by(distance)
            .limit(pool)
        )
        vec_ids = list((await session.execute(vec_stmt)).scalars())

    scores: dict[uuid.UUID, float] = {}
    for ranked in (fts_ids, vec_ids):
        for rank, pid in enumerate(ranked, start=1):
            scores[pid] = scores.get(pid, 0.0) + 1.0 / (rrf_k + rank)
    if not scores:
        return []
    papers = (await session.execute(select(CatalogPaper).where(CatalogPaper.id.in_(list(scores))))).scalars().all()
    ranked = sorted(((p, scores[p.id]) for p in papers), key=lambda t: t[1], reverse=True)
    return ranked


async def get_paper(session: AsyncSession, paper_id: uuid.UUID) -> CatalogPaper | None:
    return await session.get(CatalogPaper, paper_id)
