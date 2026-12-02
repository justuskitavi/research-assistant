"""Re-embed catalog papers and chunks with the currently configured embedding model.

Use this after changing EMBEDDING_MODEL to another model with the SAME dimension. If the
dimension changes, first add an Alembic migration that alters both vector columns,
for example:
    ALTER TABLE catalog_papers ALTER COLUMN embedding TYPE vector(768) USING NULL;
    ALTER TABLE chunks ALTER COLUMN embedding TYPE vector(768) USING NULL;  -- NOT NULL: drop chunks or re-ingest
and recreate the HNSW indexes.

    python -m scripts.reembed [--catalog] [--chunks]
"""

import argparse
import asyncio

from sqlalchemy import or_, select, update

from app.catalog.service import embed_pending
from app.db.models import CatalogPaper, User
from app.db.session import worker_session
from app.providers.embeddings import get_embedding_provider
from app.repositories.owner_scoped import ChunksRepo
from app.settings import get_settings


async def reembed_catalog() -> None:
    emb = get_embedding_provider()
    async with worker_session() as s:
        await s.execute(
            update(CatalogPaper)
            .where(or_(CatalogPaper.embedding_model.is_(None), CatalogPaper.embedding_model != emb.model_name))
            .values(embedding=None)
        )
        await s.commit()
        total = 0
        while n := await embed_pending(s, emb, limit=512, batch_size=get_settings().embedding_batch_size):
            await s.commit()
            total += n
            print(f"catalog: {total} papers embedded")


async def reembed_chunks() -> None:
    emb = get_embedding_provider()
    async with worker_session() as s:
        user_ids = list((await s.execute(select(User.id))).scalars())
    for uid in user_ids:
        async with worker_session() as s:
            repo = ChunksRepo(s, uid)
            while chunks := await repo.chunks_needing_embedding(emb.model_name, limit=256):
                vecs = await emb.embed_in_batches(
                    [f"{c.section_heading or ''}\n{c.text}" for c in chunks], get_settings().embedding_batch_size
                )
                await repo.update_embeddings([(c.id, v) for c, v in zip(chunks, vecs, strict=True)], emb.model_name)
                await s.commit()
                print(f"user {uid}: {len(chunks)} chunks re-embedded")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", action="store_true")
    p.add_argument("--chunks", action="store_true")
    a = p.parse_args()
    if not (a.catalog or a.chunks):
        a.catalog = a.chunks = True
    if a.catalog:
        asyncio.run(reembed_catalog())
    if a.chunks:
        asyncio.run(reembed_chunks())
