"""Upload / ingest / status / library endpoints and the ingestion pipeline end to end."""

import hashlib
import uuid

import httpx
import pytest
import respx
from sqlalchemy import func, select

from app.catalog.service import upsert_record
from app.db.models import Chunk
from app.repositories.owner_scoped import set_owner_scope
from app.settings import get_settings
from app.sources.base import Author, NormalizedRecord
from tests.pdfs import make_paper_pdf, make_scanned_pdf

PDF_HOST = "https://repo.example.ac.ke"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """Pretend every host resolves to a public IP, except *.internal."""

    async def fake_resolve(host, port):
        if host.endswith(".internal") or host == "localhost":
            return ["10.0.0.5"]
        return ["93.184.216.34"]

    monkeypatch.setattr("app.ingestion.acquire.resolve_host", fake_resolve)


async def upload(h, token, data: bytes, name="paper.pdf"):
    return await h.client.post("/papers/upload", headers=h.auth(token), files={"file": (name, data, "application/pdf")})


async def test_requires_auth(harness):
    assert (await harness.client.get("/papers")).status_code == 401
    r = await harness.client.get("/papers", headers=harness.auth("bogus"))
    assert r.status_code == 401


async def test_upload_ingest_ready_and_idempotent(harness, make_user):
    user, token = await make_user()
    data = make_paper_pdf()
    r = await upload(harness, token, data)
    assert r.status_code == 202, r.text
    doc = r.json()["document"]
    assert doc["status"] == "queued" and doc["sha256"] == hashlib.sha256(data).hexdigest()
    assert doc["page_count"] == 5 and doc["origin"] == "upload"
    assert len(harness.dispatcher.jobs) == 1

    # same file again -> no second document, no second job
    r2 = await upload(harness, token, data, name="renamed.pdf")
    assert r2.status_code == 200 and r2.json()["duplicate"] is True
    assert r2.json()["document"]["id"] == doc["id"]
    assert len(harness.dispatcher.jobs) == 1

    assert await harness.run_jobs() == ["ready"]
    status = (await harness.client.get(f"/papers/{doc['id']}", headers=harness.auth(token))).json()
    assert status["status"] == "ready"
    assert status["title"] == "Rainfall Variability and Maize Yields in Nakuru County"
    assert status["parser_used"] == "pymupdf" and status["chunk_count"] > 0
    assert status["abstract"].startswith("We study how rainfall")

    async with harness.session_factory() as s:
        await set_owner_scope(s, user.id)
        chunks = (await s.execute(select(Chunk).order_by(Chunk.chunk_index))).scalars().all()
    assert {c.section_heading for c in chunks} >= {"1. Introduction", "2. Methods", "3. Results"}
    assert all(c.page_start is not None and c.embedding_model == "hash-384" for c in chunks)
    assert not any("Kamau, J. (2020)" in c.text for c in chunks)  # references not chunked

    # Re-delivering the job is a no-op.
    harness.dispatcher.jobs.append((uuid.UUID(status["id"]), user.id))
    assert await harness.run_jobs() == ["ready"]

    lib = (await harness.client.get("/papers", headers=harness.auth(token))).json()
    assert lib["total"] == 1


async def test_same_file_different_users_processed_separately(harness, make_user):
    _, t1 = await make_user()
    _, t2 = await make_user()
    data = make_paper_pdf()
    a = (await upload(harness, t1, data)).json()["document"]
    b = (await upload(harness, t2, data)).json()
    assert b["duplicate"] is False and b["document"]["id"] != a["id"]


async def test_upload_validation(harness, make_user, monkeypatch):
    _, token = await make_user()
    r = await upload(harness, token, b"hello, not a pdf", name="x.pdf")
    assert r.status_code == 415
    r = await upload(harness, token, b"%PDF-1.7 garbage")
    assert r.status_code == 422
    monkeypatch.setattr(get_settings(), "max_pages", 2)
    r = await upload(harness, token, make_paper_pdf())
    assert r.status_code == 422 and "limit is 2" in r.json()["detail"]
    monkeypatch.setattr(get_settings(), "max_upload_mb", 0)
    r = await upload(harness, token, make_paper_pdf())
    assert r.status_code == 413
    assert harness.dispatcher.jobs == []


async def test_scanned_upload_fails_with_clear_status_and_retry_requeues(harness, make_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "ocr_enabled", False)
    _, token = await make_user()
    data = make_scanned_pdf()
    doc = (await upload(harness, token, data)).json()["document"]
    assert await harness.run_jobs() == ["failed"]
    status = (await harness.client.get(f"/papers/{doc['id']}", headers=harness.auth(token))).json()
    assert status["status"] == "failed" and "OCR is disabled" in status["error_message"]

    # Uploading the same failed file again re-queues it (retry), same document.
    r = await upload(harness, token, data)
    assert r.status_code == 200 and r.json()["document"]["status"] == "queued"
    assert len(harness.dispatcher.jobs) == 1


async def test_users_cannot_see_each_others_papers(harness, make_user):
    _, t1 = await make_user()
    _, t2 = await make_user()
    doc = (await upload(harness, t1, make_paper_pdf())).json()["document"]
    assert (await harness.client.get(f"/papers/{doc['id']}", headers=harness.auth(t2))).status_code == 404
    assert (await harness.client.get("/papers", headers=harness.auth(t2))).json()["total"] == 0


async def _catalog_paper(harness, **kw):
    rec = NormalizedRecord(
        **{
            "source": "oai:example",
            "source_record_id": "oai:1",
            "title": "Groundwater in Kitui",
            "authors": [Author(name="Musyoka, D")],
            "year": 2018,
            "country_code": "KE",
            "pdf_url": f"{PDF_HOST}/bitstream/1/thesis.pdf",
            "landing_page_url": f"{PDF_HOST}/handle/1/1",
            "license": "CC BY 4.0",
            **kw,
        }
    )
    async with harness.session_factory() as s:
        paper = await upsert_record(s, rec, local_countries=["KE"])
        await s.commit()
        return paper.id


@respx.mock
async def test_ingest_from_catalog_downloads_and_is_idempotent(harness, make_user):
    _, token = await make_user()
    paper_id = await _catalog_paper(harness)
    pdf = make_paper_pdf()
    route = respx.get(f"{PDF_HOST}/bitstream/1/thesis.pdf").mock(
        return_value=httpx.Response(200, content=pdf, headers={"content-type": "application/octet-stream"})
    )
    r = await harness.client.post(
        "/papers/ingest", headers=harness.auth(token), json={"catalog_paper_id": str(paper_id)}
    )
    assert r.status_code == 202, r.text
    doc = r.json()["document"]
    assert doc["origin"] == "discovery" and doc["license"] == "CC BY 4.0" and doc["sha256"] is None
    r2 = await harness.client.post(
        "/papers/ingest", headers=harness.auth(token), json={"catalog_paper_id": str(paper_id)}
    )
    assert r2.status_code == 200 and r2.json()["duplicate"] is True

    assert await harness.run_jobs() == ["ready"]
    assert route.call_count == 1
    status = (await harness.client.get(f"/papers/{doc['id']}", headers=harness.auth(token))).json()
    assert status["sha256"] == hashlib.sha256(pdf).hexdigest()
    assert status["title"] == "Groundwater in Kitui"  # catalog title preferred

    # Uploading the same bytes now is recognised as a duplicate of the discovery doc.
    r3 = await upload(harness, token, pdf)
    assert r3.status_code == 200 and r3.json()["document"]["id"] == doc["id"]


@respx.mock
async def test_ingest_download_failure_reports_landing_page(harness, make_user):
    _, token = await make_user()
    paper_id = await _catalog_paper(harness)
    respx.get(f"{PDF_HOST}/bitstream/1/thesis.pdf").mock(return_value=httpx.Response(403))
    respx.get(f"{PDF_HOST}/handle/1/1").mock(
        return_value=httpx.Response(200, html="<html><body>Please log in</body></html>")
    )
    doc = (
        await harness.client.post(
            "/papers/ingest", headers=harness.auth(token), json={"catalog_paper_id": str(paper_id)}
        )
    ).json()["document"]
    assert await harness.run_jobs() == ["failed"]
    status = (await harness.client.get(f"/papers/{doc['id']}", headers=harness.auth(token))).json()
    assert status["status"] == "failed"
    assert status["failure_landing_page_url"] == f"{PDF_HOST}/handle/1/1"
    assert "requires login" in status["error_message"]
    assert f"Download it manually from {PDF_HOST}/handle/1/1" in status["error_message"]


@respx.mock
async def test_acquire_follows_citation_pdf_url_meta(harness, make_user):
    _, token = await make_user()
    paper_id = await _catalog_paper(harness, pdf_url=None)
    respx.get(f"{PDF_HOST}/handle/1/1").mock(
        return_value=httpx.Response(
            200, html='<html><head><meta name="citation_pdf_url" content="/bitstream/1/real.pdf"></head></html>'
        )
    )
    respx.get(f"{PDF_HOST}/bitstream/1/real.pdf").mock(return_value=httpx.Response(200, content=make_paper_pdf()))
    await harness.client.post("/papers/ingest", headers=harness.auth(token), json={"catalog_paper_id": str(paper_id)})
    assert await harness.run_jobs() == ["ready"]


@respx.mock
async def test_acquire_blocks_private_addresses_including_redirects(harness, make_user):
    _, token = await make_user()
    paper_id = await _catalog_paper(harness, landing_page_url=None)
    respx.get(f"{PDF_HOST}/bitstream/1/thesis.pdf").mock(
        return_value=httpx.Response(302, headers={"location": "http://metadata.internal/latest"})
    )
    internal = respx.get("http://metadata.internal/latest")
    await harness.client.post("/papers/ingest", headers=harness.auth(token), json={"catalog_paper_id": str(paper_id)})
    assert await harness.run_jobs() == ["failed"]
    assert not internal.called
    docs = (await harness.client.get("/papers", headers=harness.auth(token))).json()["items"]
    assert "non-public address" in docs[0]["error_message"]


async def test_ingest_validation(harness, make_user):
    _, token = await make_user()
    r = await harness.client.post("/papers/ingest", headers=harness.auth(token), json={})
    assert r.status_code == 422
    r = await harness.client.post(
        "/papers/ingest", headers=harness.auth(token), json={"catalog_paper_id": "00000000-0000-0000-0000-000000000000"}
    )
    assert r.status_code == 404
    r = await harness.client.post(
        "/papers/ingest", headers=harness.auth(token), json={"source": "nope", "source_record_id": "1"}
    )
    assert r.status_code == 400


@respx.mock
async def test_ingest_live_result_refetches_from_source(harness, make_user):
    _, token = await make_user()
    work = {
        "id": "https://openalex.org/W99",
        "title": "Live paper",
        "publication_year": 2022,
        "authorships": [],
        "best_oa_location": {"pdf_url": f"{PDF_HOST}/live.pdf"},
        "primary_location": {"landing_page_url": f"{PDF_HOST}/live"},
    }
    lookup = respx.get("https://api.openalex.org/works/W99").mock(return_value=httpx.Response(200, json=work))
    respx.get(f"{PDF_HOST}/live.pdf").mock(return_value=httpx.Response(200, content=make_paper_pdf()))
    r = await harness.client.post(
        "/papers/ingest", headers=harness.auth(token), json={"source": "openalex", "source_record_id": "W99"}
    )
    assert r.status_code == 202, r.text
    assert lookup.called
    assert r.json()["document"]["catalog_paper_id"] is not None
    assert await harness.run_jobs() == ["ready"]
    async with harness.session_factory() as s:
        await set_owner_scope(s, (await _owner(harness, token)))
        assert (await s.execute(select(func.count()).select_from(Chunk))).scalar_one() > 0


async def _owner(harness, token):
    from app.auth import hash_token
    from app.db.models import User

    async with harness.session_factory() as s:
        return (await s.execute(select(User.id).where(User.api_token_hash == hash_token(token)))).scalar_one()
