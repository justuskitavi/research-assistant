"""Incremental harvest orchestration (connector-agnostic).

After every page, records are upserted and committed together with the resumption
token. A crash therefore loses at most one page, and the next run resumes from the token.
Once a run completes, the responseDate of its first page becomes the next `from` date.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.service import embed_pending, upsert_record
from app.db.models import HarvestState
from app.providers.embeddings import EmbeddingProvider
from app.settings import get_settings
from app.sources.base import SourceConnector
from app.sources.oai_pmh import OaiPmhError

log = logging.getLogger(__name__)


@dataclass
class HarvestResult:
    source: str
    status: str
    records_seen: int = 0
    records_upserted: int = 0
    pages: int = 0
    error: str | None = None


async def _get_state(session: AsyncSession, name: str) -> HarvestState:
    state = await session.get(HarvestState, name)
    if state is None:
        state = HarvestState(source_name=name, records_seen=0)
        session.add(state)
        await session.flush()
    return state


async def harvest_connector(
    session: AsyncSession,
    connector: SourceConnector,
    embedder: EmbeddingProvider | None,
    *,
    full: bool = False,
) -> HarvestResult:
    settings = get_settings()
    state = await _get_state(session, connector.name)
    result = HarvestResult(source=connector.name, status="running")

    from_date = None if full else state.last_from_datestamp
    token = None if (full or not connector.resumable) else state.last_resumption_token
    if not token:
        state.run_started_datestamp = None
    state.last_status = "running"
    state.last_run_at = datetime.now(UTC)
    await session.commit()

    restarted = False
    while True:
        try:
            async for page in connector.harvest(from_date=from_date, resumption_token=token):
                if state.run_started_datestamp is None:
                    state.run_started_datestamp = page.response_date or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                for rec in page.records:
                    result.records_seen += 1
                    if await upsert_record(session, rec, local_countries=settings.local_country_codes):
                        result.records_upserted += 1
                if embedder is not None:
                    await embed_pending(
                        session,
                        embedder,
                        limit=max(64, 2 * len(page.records)),
                        batch_size=settings.embedding_batch_size,
                    )
                result.pages += 1
                state.last_resumption_token = page.resumption_token
                state.records_seen += len(page.records)
                await session.commit()
            break
        except OaiPmhError as exc:
            await session.rollback()
            await session.refresh(state)
            if exc.code == "badResumptionToken" and token and not restarted:
                # Tokens expire. Start this run again from the last successful `from` date.
                log.warning("%s: resumption token expired; restarting from %s", connector.name, from_date)
                token, restarted = None, True
                state.last_resumption_token = None
                state.run_started_datestamp = None
                await session.commit()
                continue
            return await _fail(session, state, result, exc)
        except Exception as exc:  # network errors, robots disallow, parse errors...
            await session.rollback()
            await session.refresh(state)
            return await _fail(session, state, result, exc)

    state.last_from_datestamp = state.run_started_datestamp or state.last_from_datestamp
    state.run_started_datestamp = None
    state.last_resumption_token = None
    state.last_status = "ok"
    state.last_error = None
    await session.commit()
    result.status = "ok"
    log.info("harvest %s done: %s", connector.name, result)
    return result


async def _fail(session: AsyncSession, state: HarvestState, result: HarvestResult, exc: Exception):
    log.exception("harvest %s failed", result.source)
    state.last_status = "failed"
    state.last_error = f"{type(exc).__name__}: {exc}"[:2000]
    await session.commit()
    result.status, result.error = "failed", state.last_error
    return result
