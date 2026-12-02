import os

# Test configuration; must be set before app modules read settings.
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("EMBEDDING_PROVIDER", "hash")
os.environ.setdefault("EMBEDDING_DIM", "384")
os.environ.setdefault("LLM_PROVIDER", "fake")
os.environ.setdefault("RERANKER", "lexical")
os.environ.setdefault("GROBID_URL", "")
os.environ.setdefault("OCR_ENABLED", "false")
os.environ.setdefault("CONTACT_EMAIL", "tests@example.org")
os.environ.setdefault("SEARCH_MIN_VECTOR_SIMILARITY", "0.2")
os.environ.setdefault("ASK_MIN_SIMILARITY", "0.15")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://ra_app:ra_app@localhost:55432/ra_pytest")

# ---------------------------------------------------------------------------
# Database fixtures. Needs a pgvector Postgres reachable via TEST_ADMIN_DATABASE_URL
# (superuser), e.g. `docker compose up -d postgres` or the podman/docker command in the
# README. DB tests are skipped if it is unreachable.
# ---------------------------------------------------------------------------
import hashlib  # noqa: E402
import secrets  # noqa: E402
import uuid  # noqa: E402
from urllib.parse import urlsplit  # noqa: E402

import psycopg  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

ADMIN_URL = os.environ.get("TEST_ADMIN_DATABASE_URL", "postgresql://postgres:postgres@localhost:55432/ra_test")


@pytest.fixture(scope="session")
def database():
    app_url = os.environ["DATABASE_URL"]
    parts = urlsplit(app_url.replace("+asyncpg", ""))
    db_name, app_user, app_pw = parts.path.lstrip("/"), parts.username, parts.password
    try:
        admin = psycopg.connect(ADMIN_URL, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"test database not available: {exc}")
    with admin:
        exists = admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app_user,)).fetchone()
        if not exists:
            admin.execute(f"CREATE ROLE {app_user} LOGIN PASSWORD '{app_pw}' NOSUPERUSER NOBYPASSRLS")
        admin.execute(f"DROP DATABASE IF EXISTS {db_name} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {db_name} OWNER {app_user}")
    admin_db = ADMIN_URL.rsplit("/", 1)[0] + f"/{db_name}"
    with psycopg.connect(admin_db, autocommit=True) as conn:
        conn.execute(f"ALTER SCHEMA public OWNER TO {app_user}")
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

    from alembic.config import Config

    from alembic import command

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", app_url.replace("+asyncpg", "+psycopg"))
    command.upgrade(cfg, "head")
    yield app_url


@pytest_asyncio.fixture(scope="session")
async def engine(database):
    eng = create_async_engine(database)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session_factory(engine):
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE users, catalog_papers, harvest_state CASCADE"))
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def session(session_factory):
    async with session_factory() as s:
        yield s


@pytest_asyncio.fixture
async def make_user(session_factory):
    from app.db.models import User

    async def _make(email: str | None = None) -> tuple[User, str]:
        token = secrets.token_urlsafe(24)
        user = User(
            email=email or f"{uuid.uuid4().hex[:8]}@example.org",
            api_token_hash=hashlib.sha256(token.encode()).hexdigest(),
        )
        async with session_factory() as s:
            s.add(user)
            await s.commit()
        return user, token

    return _make


# ---------------------------------------------------------------------------
# API fixtures: the real app with external services replaced by fakes.
# ---------------------------------------------------------------------------
import httpx  # noqa: E402


class RecordingDispatcher:
    def __init__(self):
        self.jobs: list[tuple[uuid.UUID, uuid.UUID]] = []

    def enqueue_ingest(self, document_id, owner_id):
        self.jobs.append((document_id, owner_id))


class Harness:
    def __init__(self, app, client, dispatcher, storage, embedder, llm, session_factory):
        self.app, self.client, self.dispatcher = app, client, dispatcher
        self.storage, self.embedder, self.llm = storage, embedder, llm
        self.session_factory = session_factory

    @staticmethod
    def auth(token):
        return {"Authorization": f"Bearer {token}"}

    async def run_jobs(self, **kwargs):
        """Run queued ingestion jobs inline (what the Celery worker would do)."""
        from app.ingestion.pipeline import process_document
        from app.settings import get_settings

        results = []
        while self.dispatcher.jobs:
            doc_id, owner_id = self.dispatcher.jobs.pop(0)
            async with self.session_factory() as s:
                results.append(
                    await process_document(
                        s,
                        doc_id,
                        owner_id,
                        settings=get_settings(),
                        storage=self.storage,
                        embedder=self.embedder,
                        **kwargs,
                    )
                )
        return results


@pytest_asyncio.fixture
async def harness(session_factory, tmp_path):
    from app.api.deps import get_embedder, get_live_connectors
    from app.db.session import get_session
    from app.main import create_app
    from app.providers.embeddings import HashEmbeddingProvider
    from app.providers.llm import FakeLLMProvider, get_llm_provider
    from app.qa.rerank import LexicalReranker, get_reranker
    from app.sources.http import PoliteClient
    from app.storage import LocalStorage, get_storage
    from app.worker.dispatch import get_dispatcher

    app = create_app()
    dispatcher = RecordingDispatcher()
    storage = LocalStorage(tmp_path / "storage")
    embedder = HashEmbeddingProvider(384)
    llm = FakeLLMProvider()

    async def _session():
        async with session_factory() as s:
            yield s

    app.dependency_overrides.update(
        {
            get_session: _session,
            get_dispatcher: lambda: dispatcher,
            get_storage: lambda: storage,
            get_embedder: lambda: embedder,
            get_llm_provider: lambda: llm,
            get_reranker: lambda: LexicalReranker(),
            get_live_connectors: lambda: [],
        }
    )
    app.state.http = PoliteClient(backoff_base=0, max_retries=0)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield Harness(app, client, dispatcher, storage, embedder, llm, session_factory)
    await app.state.http.aclose()
