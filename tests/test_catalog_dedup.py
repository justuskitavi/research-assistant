from pathlib import Path

import httpx
import respx
from sqlalchemy import func, select

from app.catalog.harvest import harvest_connector
from app.catalog.service import upsert_record
from app.db.models import CatalogPaper, CatalogSource, DocumentType, HarvestState
from app.providers.embeddings import HashEmbeddingProvider
from app.sources.base import Author, NormalizedRecord
from app.sources.http import PoliteClient
from app.sources.oai_pmh import OaiPmhConnector, RepositoryConfig

FIX = Path(__file__).parent / "fixtures" / "oai"
BASE = "https://repo.example.ac.ke/oai/request"
LOCAL = ["KE", "UG", "TZ"]


def rec(**kw) -> NormalizedRecord:
    base = dict(
        source="oai:a",
        source_record_id="1",
        title="Maize Yields Under Drought",
        authors=[Author(name="Kamau, John")],
        year=2021,
    )
    return NormalizedRecord(**{**base, **kw})


async def count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_dedup_by_doi_keeps_all_sources(session):
    a = await upsert_record(
        session,
        rec(doi="10.1234/x", pdf_url=None, landing_page_url="https://a/1", country_code="KE"),
        local_countries=LOCAL,
    )
    b = await upsert_record(
        session,
        rec(
            source="openalex",
            source_record_id="W1",
            title="Maize yields under drought.",
            doi="10.1234/x",
            pdf_url="https://b/1.pdf",
            abstract="Longer abstract text here.",
        ),
        local_countries=LOCAL,
    )
    await session.commit()
    assert a.id == b.id
    assert await count(session, CatalogPaper) == 1
    assert await count(session, CatalogSource) == 2
    assert b.pdf_url == "https://b/1.pdf"  # gap filled
    assert b.landing_page_url == "https://a/1"  # primary kept
    assert b.abstract == "Longer abstract text here."
    assert b.is_local is True  # a Kenyan source makes the merged record local
    urls = {(s.source, s.landing_page_url, s.pdf_url) for s in b.sources}
    assert ("oai:a", "https://a/1", None) in urls and ("openalex", None, "https://b/1.pdf") in urls


async def test_dedup_by_title_author_year(session):
    a = await upsert_record(session, rec(), local_countries=LOCAL)
    b = await upsert_record(
        session,
        rec(
            source="core",
            source_record_id="9",
            title="MAIZE YIELDS: under drought",
            authors=[Author(name="John Kamau")],
            doi="10.9999/new",
        ),
        local_countries=LOCAL,
    )
    await session.commit()
    assert a.id == b.id
    assert b.doi == "10.9999/new"


async def test_no_merge_when_year_or_author_differs_or_dois_conflict(session):
    await upsert_record(session, rec(doi="10.1111/a"), local_countries=LOCAL)
    await upsert_record(session, rec(source="b", source_record_id="2", year=2022), local_countries=LOCAL)
    await upsert_record(
        session,
        rec(source="c", source_record_id="3", authors=[Author(name="Otieno, P")]),
        local_countries=LOCAL,
    )
    await upsert_record(session, rec(source="d", source_record_id="4", doi="10.2222/b"), local_countries=LOCAL)
    await upsert_record(session, rec(source="e", source_record_id="5", authors=[]), local_countries=LOCAL)
    await session.commit()
    assert await count(session, CatalogPaper) == 5


async def test_primary_source_update_overwrites_and_secondary_only_fills(session):
    await upsert_record(session, rec(document_type=DocumentType.thesis), local_countries=LOCAL)
    await upsert_record(
        session,
        rec(
            source="x",
            source_record_id="9",
            title="Different Title?",
            doi=None,
            document_type=DocumentType.journal_article,
            language="en",
        ),
        local_countries=LOCAL,
    )  # no match -> separate paper
    p = await upsert_record(session, rec(title="Maize Yields Under Drought (revised)"), local_countries=LOCAL)
    await session.commit()
    assert p.title == "Maize Yields Under Drought (revised)"
    assert p.title_normalized == "maize yields under drought revised"
    assert p.document_type == DocumentType.thesis


async def test_deleted_record_deactivates_paper_when_all_sources_deleted(session):
    p = await upsert_record(session, rec(), local_countries=LOCAL)
    await upsert_record(session, rec(title="", deleted=True), local_countries=LOCAL)
    await session.commit()
    await session.refresh(p)
    assert p.is_active is False
    # Unknown deleted record is a no-op
    assert await upsert_record(session, rec(source_record_id="zzz", deleted=True), local_countries=LOCAL) is None


def _repo():
    return RepositoryConfig(
        name="example",
        institution="Egerton University",
        country_code="KE",
        base_url=BASE,
        rate_limit_per_sec=0,
        enabled=True,
    )


@respx.mock
async def test_harvest_end_to_end_incremental(session):
    respx.get("https://repo.example.ac.ke/robots.txt").mock(return_value=httpx.Response(404))
    route = respx.get(BASE).mock(
        side_effect=[
            httpx.Response(200, content=(FIX / "dspace_page1.xml").read_bytes()),
            httpx.Response(200, content=(FIX / "dspace_page2.xml").read_bytes()),
            httpx.Response(200, content=(FIX / "no_records.xml").read_bytes()),
        ]
    )
    embedder = HashEmbeddingProvider(384)
    async with PoliteClient(backoff_base=0) as client:
        conn = OaiPmhConnector(_repo(), client)
        result = await harvest_connector(session, conn, embedder)
        assert result.status == "ok" and result.pages == 2
        papers = (await session.execute(select(CatalogPaper))).scalars().all()
        assert len(papers) == 3
        assert all(p.embedding is not None and p.is_local for p in papers)
        state = await session.get(HarvestState, "oai:example")
        assert state.last_from_datestamp == "2026-11-30T02:00:00Z"
        assert state.last_resumption_token is None

        # Second run is incremental: uses `from` = first responseDate of previous run.
        result2 = await harvest_connector(session, conn, embedder)
        assert result2.status == "ok" and result2.records_seen == 0
        assert dict(route.calls[2].request.url.params)["from"] == "2026-11-30"


@respx.mock
async def test_harvest_failure_keeps_token_for_resume_and_restarts_on_bad_token(session):
    respx.get("https://repo.example.ac.ke/robots.txt").mock(return_value=httpx.Response(404))
    route = respx.get(BASE).mock(
        side_effect=[
            httpx.Response(200, content=(FIX / "dspace_page1.xml").read_bytes()),
            httpx.Response(500),  # page 2 fails (retries disabled below)
            httpx.Response(200, content=(FIX / "bad_token.xml").read_bytes()),  # resume: token expired
            httpx.Response(200, content=(FIX / "dspace_page2.xml").read_bytes()),  # restart
        ]
    )
    async with PoliteClient(backoff_base=0, max_retries=0) as client:
        conn = OaiPmhConnector(_repo(), client)
        r1 = await harvest_connector(session, conn, None)
        assert r1.status == "failed" and "500" in r1.error
        state = await session.get(HarvestState, "oai:example")
        assert state.last_resumption_token == "oai_dc////100"
        assert state.last_from_datestamp is None

        r2 = await harvest_connector(session, conn, None)
        assert r2.status == "ok"
        assert dict(route.calls[2].request.url.params) == {"verb": "ListRecords", "resumptionToken": "oai_dc////100"}
        assert "resumptionToken" not in dict(route.calls[3].request.url.params)
        await session.refresh(state)
        assert state.last_status == "ok" and state.last_resumption_token is None
