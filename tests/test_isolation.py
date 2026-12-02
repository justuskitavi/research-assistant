"""Per-user isolation: one user can never retrieve another user's chunks.

Two independent layers are tested:
1. the data-access layer (owner-bound repositories), and
2. Postgres row-level security, by issuing raw SQL with NO owner predicate.
"""

import pytest
from sqlalchemy import text

from app.db.models import DocumentOrigin, DocumentStatus
from app.providers.embeddings import HashEmbeddingProvider
from app.repositories.owner_scoped import (
    ChunkIn,
    ChunksRepo,
    DocumentsRepo,
    SectionIn,
    set_owner_scope,
)

EMB = HashEmbeddingProvider(384)
SECRET = "Alice's unpublished results on malaria vaccine efficacy in Kisumu"


async def _ingest(session_factory, owner_id, body: str, sha: str):
    async with session_factory() as s:
        docs = DocumentsRepo(s, owner_id)
        doc = await docs.create(
            origin=DocumentOrigin.upload, sha256=sha, title="Private", status=DocumentStatus.processing
        )
        vec = (await EMB.embed_documents([body]))[0]
        await ChunksRepo(s, owner_id).replace_document_content(
            doc.id,
            sections=[SectionIn("Results", 1, 1)],
            references=[],
            chunks=[ChunkIn(0, "Results", 1, 1, body, 12, vec)],
            embedding_model=EMB.model_name,
        )
        await docs.set_status(doc.id, DocumentStatus.ready)
        await s.commit()
        return doc.id


async def test_user_cannot_retrieve_other_users_chunks(session_factory, make_user):
    alice, _ = await make_user("alice@example.org")
    bob, _ = await make_user("bob@example.org")
    alice_doc = await _ingest(session_factory, alice.id, SECRET, "a" * 64)
    await _ingest(session_factory, bob.id, "Bob's notes on soil erosion in Machakos", "b" * 64)
    qvec = await EMB.embed_query("malaria vaccine efficacy Kisumu")

    async with session_factory() as s:
        # Alice finds her own chunk.
        hits = await ChunksRepo(s, alice.id).search(qvec, k=10)
        assert any(SECRET in h.chunk.text for h in hits)

        # Bob searching the same query never sees it...
        bob_hits = await ChunksRepo(s, bob.id).search(qvec, k=10)
        assert all(h.chunk.owner_id == bob.id for h in bob_hits)
        assert not any(SECRET in h.chunk.text for h in bob_hits)

        # ...not even when he passes Alice's document id explicitly.
        assert await ChunksRepo(s, bob.id).search(qvec, k=10, document_ids=[alice_doc]) == []
        assert await DocumentsRepo(s, bob.id).get(alice_doc) is None
        assert await DocumentsRepo(s, bob.id).ready_document_ids([alice_doc]) == []


async def test_rls_blocks_raw_sql_without_owner_filter(session_factory, make_user):
    alice, _ = await make_user()
    bob, _ = await make_user()
    await _ingest(session_factory, alice.id, SECRET, "c" * 64)

    async with session_factory() as s:
        # No scope set at all -> RLS hides every row.
        n = (await s.execute(text("SELECT count(*) FROM chunks"))).scalar_one()
        assert n == 0
        await s.rollback()

        # Scoped as Bob, an unfiltered query still cannot see Alice's rows.
        await set_owner_scope(s, bob.id)
        assert (await s.execute(text("SELECT count(*) FROM chunks"))).scalar_one() == 0
        assert (await s.execute(text("SELECT count(*) FROM documents"))).scalar_one() == 0
        await s.rollback()

        # Scoped as Alice she sees exactly her row.
        await set_owner_scope(s, alice.id)
        assert (await s.execute(text("SELECT count(*) FROM chunks"))).scalar_one() == 1
        await s.rollback()


async def test_rls_blocks_writes_into_other_users_scope(session_factory, make_user):
    alice, _ = await make_user()
    bob, _ = await make_user()
    async with session_factory() as s:
        await set_owner_scope(s, bob.id)
        with pytest.raises(Exception, match="row-level security"):
            await s.execute(
                text(
                    "INSERT INTO documents (id, owner_id, origin, status, ocr_applied, chunk_count) "
                    "VALUES (gen_random_uuid(), :o, 'upload', 'queued', false, 0)"
                ),
                {"o": str(alice.id)},
            )
        await s.rollback()


def test_repositories_require_owner():
    with pytest.raises(ValueError):
        ChunksRepo(None, None)  # type: ignore[arg-type]
