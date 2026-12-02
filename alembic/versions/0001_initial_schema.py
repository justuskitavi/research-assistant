"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-02 16:41:03.130381
"""

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from alembic import op
from app.settings import get_settings

# The vector dimension is fixed at migration time from EMBEDDING_DIM. Changing embedding
# model to one with a different dimension requires a new migration + re-embed
# (see scripts/reembed.py and README).
EMBEDDING_DIM = get_settings().embedding_dim

OWNER_SCOPED_TABLES = ("documents", "document_sections", "document_references", "chunks")

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Normally created by docker/postgres/init.sh as superuser; this is a no-op then.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "catalog_papers",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_normalized", sa.Text(), nullable=False),
        sa.Column("authors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("first_author_normalized", sa.Text(), nullable=True),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("institution", sa.Text(), nullable=True),
        sa.Column("institution_normalized", sa.Text(), nullable=True),
        sa.Column("department", sa.Text(), nullable=True),
        sa.Column("country_code", sa.String(length=2), nullable=True),
        sa.Column("is_local", sa.Boolean(), nullable=False),
        sa.Column(
            "document_type",
            sa.Enum("thesis", "journal_article", "conference_paper", "other", name="document_type"),
            nullable=False,
        ),
        sa.Column("keywords", sa.ARRAY(sa.Text()), nullable=False),
        sa.Column("keywords_text", sa.Text(), nullable=True),
        sa.Column("language", sa.String(length=16), nullable=True),
        sa.Column("license", sa.Text(), nullable=True),
        sa.Column("doi", sa.Text(), nullable=True),
        sa.Column("handle", sa.Text(), nullable=True),
        sa.Column("landing_page_url", sa.Text(), nullable=True),
        sa.Column("pdf_url", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("source_record_id", sa.Text(), nullable=False),
        sa.Column("harvested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "search_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "setweight(to_tsvector('english', coalesce(title, '')), 'A') || setweight(to_tsvector('english', coalesce(keywords_text, '')), 'B') || setweight(to_tsvector('english', coalesce(abstract, '')), 'C')",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=True),
        sa.Column("embedding_model", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("doi"),
    )
    op.create_index(
        "ix_catalog_dedup_key", "catalog_papers", ["title_normalized", "first_author_normalized", "year"], unique=False
    )
    op.create_index(
        "ix_catalog_embedding_hnsw",
        "catalog_papers",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index("ix_catalog_local", "catalog_papers", ["is_local", "country_code"], unique=False)
    op.create_index("ix_catalog_search_tsv", "catalog_papers", ["search_tsv"], unique=False, postgresql_using="gin")
    op.create_table(
        "harvest_state",
        sa.Column("source_name", sa.String(length=128), nullable=False),
        sa.Column("last_from_datestamp", sa.String(length=32), nullable=True),
        sa.Column("last_resumption_token", sa.Text(), nullable=True),
        sa.Column("run_started_datestamp", sa.String(length=32), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("records_seen", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("source_name"),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("api_token_hash", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("api_token_hash"),
        sa.UniqueConstraint("email"),
    )
    op.create_table(
        "catalog_sources",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("catalog_paper_id", sa.UUID(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("source_record_id", sa.Text(), nullable=False),
        sa.Column("landing_page_url", sa.Text(), nullable=True),
        sa.Column("pdf_url", sa.Text(), nullable=True),
        sa.Column("license", sa.Text(), nullable=True),
        sa.Column("raw", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("datestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("harvested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["catalog_paper_id"], ["catalog_papers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("source", "source_record_id", name="uq_source_record"),
    )
    op.create_index(op.f("ix_catalog_sources_catalog_paper_id"), "catalog_sources", ["catalog_paper_id"], unique=False)
    op.create_table(
        "documents",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("catalog_paper_id", sa.UUID(), nullable=True),
        sa.Column("origin", sa.Enum("upload", "discovery", name="document_origin"), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("storage_key", sa.Text(), nullable=True),
        sa.Column("original_filename", sa.Text(), nullable=True),
        sa.Column("status", sa.Enum("queued", "processing", "ready", "failed", name="document_status"), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("failure_landing_page_url", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("abstract", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("parser_used", sa.String(length=32), nullable=True),
        sa.Column("ocr_applied", sa.Boolean(), nullable=False),
        sa.Column("license", sa.Text(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["catalog_paper_id"], ["catalog_papers.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "catalog_paper_id", name="uq_document_owner_catalog"),
        sa.UniqueConstraint("owner_id", "sha256", name="uq_document_owner_sha256"),
    )
    op.create_index(op.f("ix_documents_owner_id"), "documents", ["owner_id"], unique=False)
    op.create_table(
        "chunks",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("section_heading", sa.Text(), nullable=True),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
        sa.Column("embedding_model", sa.String(length=200), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("document_id", "chunk_index", name="uq_chunk_doc_index"),
    )
    op.create_index(op.f("ix_chunks_document_id"), "chunks", ["document_id"], unique=False)
    op.create_index(
        "ix_chunks_embedding_hnsw",
        "chunks",
        ["embedding"],
        unique=False,
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(op.f("ix_chunks_owner_id"), "chunks", ["owner_id"], unique=False)
    op.create_table(
        "document_references",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("doi", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_document_references_document_id"), "document_references", ["document_id"], unique=False)
    op.create_index(op.f("ix_document_references_owner_id"), "document_references", ["owner_id"], unique=False)
    op.create_table(
        "document_sections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("document_id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_document_sections_document_id"), "document_sections", ["document_id"], unique=False)
    op.create_index(op.f("ix_document_sections_owner_id"), "document_sections", ["owner_id"], unique=False)

    # Row-level security: defence in depth on top of owner filtering in app/repositories.
    # The app sets `app.current_user_id` per transaction (set_config(..., is_local=true)).
    # When it is unset, the policy matches nothing. FORCE makes RLS apply to the table
    # owner too (the app role owns the tables); only superusers bypass it.
    for table in OWNER_SCOPED_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_owner_isolation ON {table}
            USING (owner_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            WITH CHECK (owner_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)
            """
        )


def downgrade() -> None:
    for table in OWNER_SCOPED_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {table}_owner_isolation ON {table}")
    op.drop_index(op.f("ix_document_sections_owner_id"), table_name="document_sections")
    op.drop_index(op.f("ix_document_sections_document_id"), table_name="document_sections")
    op.drop_table("document_sections")
    op.drop_index(op.f("ix_document_references_owner_id"), table_name="document_references")
    op.drop_index(op.f("ix_document_references_document_id"), table_name="document_references")
    op.drop_table("document_references")
    op.drop_index(op.f("ix_chunks_owner_id"), table_name="chunks")
    op.drop_index(
        "ix_chunks_embedding_hnsw",
        table_name="chunks",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.drop_index(op.f("ix_chunks_document_id"), table_name="chunks")
    op.drop_table("chunks")
    op.drop_index(op.f("ix_documents_owner_id"), table_name="documents")
    op.drop_table("documents")
    op.drop_index(op.f("ix_catalog_sources_catalog_paper_id"), table_name="catalog_sources")
    op.drop_table("catalog_sources")
    op.drop_table("users")
    op.drop_table("harvest_state")
    op.drop_index("ix_catalog_search_tsv", table_name="catalog_papers", postgresql_using="gin")
    op.drop_index("ix_catalog_local", table_name="catalog_papers")
    op.drop_index(
        "ix_catalog_embedding_hnsw",
        table_name="catalog_papers",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.drop_index("ix_catalog_dedup_key", table_name="catalog_papers")
    op.drop_table("catalog_papers")
    for enum_name in ("document_status", "document_origin", "document_type"):
        op.execute(f"DROP TYPE IF EXISTS {enum_name}")
