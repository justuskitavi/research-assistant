"""Celery tasks. Each runs its async job in a fresh event loop with its own DB engine."""

from __future__ import annotations

import asyncio
import logging
import uuid

from app.catalog.harvest import harvest_connector
from app.db.session import worker_session
from app.ingestion.pipeline import process_document
from app.providers.embeddings import get_embedding_provider
from app.settings import get_settings
from app.sources.http import PoliteClient
from app.sources.registry import build_harvest_connectors
from app.storage import get_storage
from app.worker.celery_app import celery_app

log = logging.getLogger(__name__)


@celery_app.task(name="app.worker.tasks.ingest_document")
def ingest_document(document_id: str, owner_id: str) -> str | None:
    async def run():
        async with worker_session() as session:
            status = await process_document(
                session,
                uuid.UUID(document_id),
                uuid.UUID(owner_id),
                settings=get_settings(),
                storage=get_storage(),
                embedder=get_embedding_provider(),
            )
            return status.value if status else None

    return asyncio.run(run())


async def _harvest(only: str | None = None, full: bool = False) -> list[dict]:
    results = []
    async with PoliteClient() as client:
        connectors = build_harvest_connectors(client, only=only)
        if not connectors:
            log.warning("no harvest connectors enabled (see config/repositories.yaml)")
        for conn in connectors:
            async with worker_session() as session:
                r = await harvest_connector(session, conn, get_embedding_provider(), full=full)
                results.append(r.__dict__)
    return results


@celery_app.task(name="app.worker.tasks.harvest_all")
def harvest_all() -> list[dict]:
    return asyncio.run(_harvest())


@celery_app.task(name="app.worker.tasks.harvest_source")
def harvest_source(name: str, full: bool = False) -> list[dict]:
    return asyncio.run(_harvest(only=name, full=full))
