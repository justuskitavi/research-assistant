"""Owner-scoped data access for documents and chunks.

ISOLATION CONTRACT. Every query on user data goes through these repositories:
- A repository is constructed with an `owner_id`. No method exists without one.
- Every query has an explicit `owner_id = :owner` predicate.
- Before each operation the transaction-local Postgres setting `app.current_user_id`
  is set. Row-level security policies (migration 0001) use it as a second, independent
  barrier: even a query that forgot the predicate cannot see other users' rows.

Route handlers and workers must not query Document/Chunk models directly.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Chunk,
    Document,
    DocumentReference,
    DocumentSection,
    DocumentStatus,
)


async def set_owner_scope(session: AsyncSession, owner_id: uuid.UUID) -> None:
    """Bind the current transaction to owner_id for RLS (transaction-local)."""
    await session.execute(text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": str(owner_id)})


class _OwnerScoped:
    def __init__(self, session: AsyncSession, owner_id: uuid.UUID) -> None:
        if owner_id is None:
            raise ValueError("owner_id is required")
        self.session = session
        self.owner_id = owner_id

    async def _scope(self) -> None:
        await set_owner_scope(self.session, self.owner_id)


class DocumentsRepo(_OwnerScoped):
    async def get(self, document_id: uuid.UUID) -> Document | None:
        await self._scope()
        return (
            await self.session.execute(
                select(Document)
                .where(Document.id == document_id, Document.owner_id == self.owner_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()

    async def list(self, *, limit: int = 50, offset: int = 0) -> tuple[Sequence[Document], int]:
        await self._scope()
        base = select(Document).where(Document.owner_id == self.owner_id)
        total = (await self.session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
        rows = (
            (await self.session.execute(base.order_by(Document.created_at.desc()).limit(limit).offset(offset)))
            .scalars()
            .all()
        )
        return rows, total

    async def get_by_sha256(self, sha256: str) -> Document | None:
        await self._scope()
        return (
            await self.session.execute(
                select(Document).where(Document.owner_id == self.owner_id, Document.sha256 == sha256)
            )
        ).scalar_one_or_none()

    async def get_by_catalog_paper(self, catalog_paper_id: uuid.UUID) -> Document | None:
        await self._scope()
        return (
            await self.session.execute(
                select(Document).where(
                    Document.owner_id == self.owner_id, Document.catalog_paper_id == catalog_paper_id
                )
            )
        ).scalar_one_or_none()

    async def create(self, **fields) -> Document:
        await self._scope()
        doc = Document(owner_id=self.owner_id, **fields)
        self.session.add(doc)
        await self.session.flush()
        return doc

    async def set_status(
        self,
        document_id: uuid.UUID,
        status: DocumentStatus,
        *,
        error_message: str | None = None,
        failure_landing_page_url: str | None = None,
        **fields,
    ) -> None:
        await self._scope()
        await self.session.execute(
            update(Document)
            .where(Document.id == document_id, Document.owner_id == self.owner_id)
            .values(
                status=status,
                error_message=error_message,
                failure_landing_page_url=failure_landing_page_url,
                updated_at=func.now(),
                **fields,
            )
        )

    async def ready_document_ids(self, document_ids: list[uuid.UUID] | None) -> list[uuid.UUID]:
        await self._scope()
        stmt = select(Document.id).where(Document.owner_id == self.owner_id, Document.status == DocumentStatus.ready)
        if document_ids is not None:
            stmt = stmt.where(Document.id.in_(document_ids))
        return list((await self.session.execute(stmt)).scalars())


@dataclass
class SectionIn:
    heading: str
    page_start: int | None
    page_end: int | None


@dataclass
class ChunkIn:
    chunk_index: int
    section_heading: str | None
    page_start: int | None
    page_end: int | None
    text: str
    token_count: int
    embedding: list[float]


@dataclass
class ChunkHit:
    chunk: Chunk
    document_title: str | None
    similarity: float


class ChunksRepo(_OwnerScoped):
    async def replace_document_content(
        self,
        document_id: uuid.UUID,
        *,
        sections: list[SectionIn],
        references: list[tuple[str, str | None]],
        chunks: list[ChunkIn],
        embedding_model: str,
    ) -> None:
        """Idempotently (re)write sections, references and chunks of one document."""
        await self._scope()
        owned = (
            await self.session.execute(
                select(Document.id).where(Document.id == document_id, Document.owner_id == self.owner_id)
            )
        ).scalar_one_or_none()
        if owned is None:
            raise PermissionError("document not found for this owner")
        for model in (Chunk, DocumentSection, DocumentReference):
            await self.session.execute(
                delete(model).where(model.document_id == document_id, model.owner_id == self.owner_id)
            )
        self.session.add_all(
            DocumentSection(
                document_id=document_id,
                owner_id=self.owner_id,
                ordinal=i,
                heading=s.heading,
                page_start=s.page_start,
                page_end=s.page_end,
            )
            for i, s in enumerate(sections)
        )
        self.session.add_all(
            DocumentReference(document_id=document_id, owner_id=self.owner_id, ordinal=i, raw_text=raw, doi=doi)
            for i, (raw, doi) in enumerate(references)
        )
        self.session.add_all(
            Chunk(
                document_id=document_id,
                owner_id=self.owner_id,
                chunk_index=c.chunk_index,
                section_heading=c.section_heading,
                page_start=c.page_start,
                page_end=c.page_end,
                text=c.text,
                token_count=c.token_count,
                embedding=c.embedding,
                embedding_model=embedding_model,
            )
            for c in chunks
        )
        await self.session.flush()

    async def search(
        self,
        query_embedding: list[float],
        *,
        k: int,
        document_ids: list[uuid.UUID] | None = None,
    ) -> list[ChunkHit]:
        """Nearest chunks among this owner's READY documents (optionally restricted)."""
        await self._scope()
        await self.session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
        distance = Chunk.embedding.cosine_distance(query_embedding)
        stmt = (
            select(Chunk, Document.title, (1 - distance).label("similarity"))
            .join(Document, Document.id == Chunk.document_id)
            .where(
                Chunk.owner_id == self.owner_id,
                Document.owner_id == self.owner_id,
                Document.status == DocumentStatus.ready,
            )
            .order_by(distance)
            .limit(k)
        )
        if document_ids is not None:
            stmt = stmt.where(Chunk.document_id.in_(document_ids))
        rows = (await self.session.execute(stmt)).all()
        return [ChunkHit(chunk=c, document_title=t, similarity=float(s)) for c, t, s in rows]

    async def count_for_document(self, document_id: uuid.UUID) -> int:
        await self._scope()
        return (
            await self.session.execute(
                select(func.count())
                .select_from(Chunk)
                .where(Chunk.document_id == document_id, Chunk.owner_id == self.owner_id)
            )
        ).scalar_one()

    async def chunks_needing_embedding(self, model_name: str, *, limit: int) -> list[Chunk]:
        """Chunks of this owner embedded with a different model (for re-embedding)."""
        await self._scope()
        return list(
            (
                await self.session.execute(
                    select(Chunk)
                    .join(Document, Document.id == Chunk.document_id)
                    .where(Chunk.owner_id == self.owner_id, Chunk.embedding_model != model_name)
                    .limit(limit)
                )
            ).scalars()
        )

    async def update_embeddings(self, updates: list[tuple[uuid.UUID, list[float]]], model_name: str) -> None:
        await self._scope()
        for chunk_id, vec in updates:
            await self.session.execute(
                update(Chunk)
                .where(Chunk.id == chunk_id, Chunk.owner_id == self.owner_id)
                .values(embedding=vec, embedding_model=model_name)
            )
