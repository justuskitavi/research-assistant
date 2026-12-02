"""Thin seam between the API and the job queue (overridden in tests)."""

from __future__ import annotations

import uuid
from typing import Protocol


class Dispatcher(Protocol):
    def enqueue_ingest(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> None: ...


class CeleryDispatcher:
    def enqueue_ingest(self, document_id: uuid.UUID, owner_id: uuid.UUID) -> None:
        from app.worker.celery_app import celery_app

        celery_app.send_task("app.worker.tasks.ingest_document", args=[str(document_id), str(owner_id)], queue="ingest")


def get_dispatcher() -> Dispatcher:
    return CeleryDispatcher()
