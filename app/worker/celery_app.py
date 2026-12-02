"""Celery application.

Queues:
- `ingest`: per-document ingestion (CPU-heavy: parsing, OCR, embeddings).
- `harvest`: catalog harvesting. Run it with --concurrency=1 so the per-host rate
  limits (which live in-process) stay accurate.
"""

from celery import Celery
from celery.schedules import crontab

from app.settings import get_settings

settings = get_settings()

celery_app = Celery("research_assistant", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,  # re-deliver if a worker dies mid-task (the pipeline is idempotent)
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_routes={
        "app.worker.tasks.ingest_document": {"queue": "ingest"},
        "app.worker.tasks.harvest_all": {"queue": "harvest"},
        "app.worker.tasks.harvest_source": {"queue": "harvest"},
    },
    task_soft_time_limit=60 * 60,
    task_time_limit=65 * 60,
    beat_schedule={
        "daily-incremental-harvest": {
            "task": "app.worker.tasks.harvest_all",
            "schedule": crontab(hour=settings.harvest_schedule_hour_utc, minute=0),
        },
    },
    timezone="UTC",
    include=["app.worker.tasks"],
)
