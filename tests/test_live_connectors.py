import json
from pathlib import Path

import httpx
import pytest
import respx

from app.db.models import DocumentType
from app.settings import get_settings
from app.sources.arxiv import ArxivConnector, build_query
from app.sources.base import SearchFilters
from app.sources.http import PoliteClient
from app.sources.openalex import OpenAlexConnector, rebuild_abstract
from app.sources.semantic_scholar import SemanticScholarConnector

FIX = Path(__file__).parent / "fixtures" / "live"


def load(name):
    return json.loads((FIX / name).read_text())


def test_rebuild_abstract():
    assert rebuild_abstract({"b": [1], "a": [0, 2]}) == "a b a"
    assert rebuild_abstract(None) is None


@respx.mock
async def test_openalex_search_maps_fields_and_kenya_filter():
    route = respx.get("https://api.openalex.org/works").mock(
        return_value=httpx.Response(200, json=load("openalex_search.json"))
    )
    async with PoliteClient(backoff_base=0) as client:
        conn = OpenAlexConnector(client)
        recs = await conn.search("maize", filters=SearchFilters(kenya_only=True, year_from=2019), limit=10)
    params = dict(route.calls[0].request.url.params)
    assert params["search"] == "maize"
    assert "authorships.institutions.country_code:KE" in params["filter"]
    assert "from_publication_date:2019-01-01" in params["filter"]

    a, b = recs
    assert a.source_record_id == "W4200000001"
    assert a.doi == "10.1016/j.agsy.2021.103100"
    assert a.abstract == "We study maize adoption of maize"
    assert a.country_code == "KE" and a.institution == "University of Nairobi"
    assert a.pdf_url == "https://repo.example.org/1.pdf" and a.license == "cc-by"
    assert a.document_type == DocumentType.journal_article
    assert [x.name for x in a.authors] == ["Jane Wambui", "Tom Smith"]
    assert b.document_type == DocumentType.thesis and b.country_code == "NL" and b.abstract is None


@respx.mock
async def test_openalex_harvest_requires_key_and_pages_cursor(monkeypatch):
    async with PoliteClient(backoff_base=0) as client:
        with pytest.raises(RuntimeError):
            [p async for p in OpenAlexConnector(client).harvest()]

    monkeypatch.setattr(get_settings(), "openalex_api_key", "k")
    page1 = load("openalex_search.json") | {"meta": {"next_cursor": "CUR2"}}
    page2 = {"meta": {"next_cursor": "CUR3"}, "results": []}
    route = respx.get("https://api.openalex.org/works").mock(
        side_effect=[httpx.Response(200, json=page1), httpx.Response(200, json=page2)]
    )
    async with PoliteClient(backoff_base=0) as client:
        pages = [p async for p in OpenAlexConnector(client).harvest()]
    assert [len(p.records) for p in pages] == [2, 0]
    assert pages[-1].resumption_token is None  # empty page ends harvest
    p1, p2 = (dict(c.request.url.params) for c in route.calls)
    assert p1["cursor"] == "*" and p2["cursor"] == "CUR2" and p1["api_key"] == "k"


@respx.mock
async def test_semantic_scholar_search(monkeypatch):
    monkeypatch.setattr(get_settings(), "semantic_scholar_api_key", "s2key")
    route = respx.get("https://api.semanticscholar.org/graph/v1/paper/search").mock(
        return_value=httpx.Response(200, json=load("s2_search.json"))
    )
    async with PoliteClient(backoff_base=0) as client:
        conn = SemanticScholarConnector(client)
        recs = await conn.search("maize", filters=SearchFilters(year_from=2020, year_to=2023), limit=5)
        assert await conn.search("x", filters=SearchFilters(kenya_only=True), limit=5) == []
    (rec,) = recs  # untitled entry dropped
    assert rec.doi == "10.3390/rs14010001" and rec.pdf_url == "https://www.mdpi.com/x.pdf"
    assert rec.document_type == DocumentType.journal_article
    req = route.calls[0].request
    assert req.headers["x-api-key"] == "s2key"
    assert dict(req.url.params)["year"] == "2020-2023"


def test_arxiv_build_query():
    assert build_query("maize yield", SearchFilters()) == "all:maize AND all:yield"
    assert build_query("maize", SearchFilters(year_from=2020)) == (
        "(all:maize) AND submittedDate:[202001010000 TO 210012312359]"
    )


@respx.mock
async def test_arxiv_search_parses_atom():
    respx.get("https://export.arxiv.org/api/query").mock(
        return_value=httpx.Response(200, content=(FIX / "arxiv_search.xml").read_bytes())
    )
    async with PoliteClient(backoff_base=0) as client:
        conn = ArxivConnector(client)
        (rec,) = await conn.search("maize", filters=SearchFilters(), limit=5)
    assert rec.source_record_id == "2301.01234"
    assert rec.title == "Deep Learning for Crop Yield Forecasting"
    assert rec.abstract == "We propose a model for maize yield forecasting."
    assert rec.pdf_url == "http://arxiv.org/pdf/2301.01234v2"
    assert rec.year == 2023 and rec.doi == "10.48550/arxiv.2301.01234"


@respx.mock
async def test_core_harvest(monkeypatch):
    from app.sources.core import CoreConnector

    s = get_settings()
    monkeypatch.setattr(s, "core_enabled", True)
    monkeypatch.setattr(s, "core_api_key", "corekey")
    prov = respx.get("https://api.core.ac.uk/v3/search/data-providers").mock(
        return_value=httpx.Response(200, json=load("core_providers.json"))
    )
    works = respx.get("https://api.core.ac.uk/v3/search/works").mock(
        return_value=httpx.Response(200, json=load("core_works.json"))
    )
    async with PoliteClient(backoff_base=0) as client:
        conn = CoreConnector(client)
        conn.client.set_rate_limit("api.core.ac.uk", 0)
        pages = [p async for p in conn.harvest()]
    (rec,) = pages[0].records
    assert dict(prov.calls[0].request.url.params)["q"] == "location.countryCode:ke"
    assert dict(works.calls[0].request.url.params)["q"] == "dataProviders:4242"
    assert works.calls[0].request.headers["Authorization"] == "Bearer corekey"
    assert rec.year == 2017 and rec.country_code == "KE" and rec.document_type == DocumentType.thesis
    assert rec.pdf_url == "https://core.ac.uk/download/991.pdf" and rec.language == "en"
    assert rec.institution == "Example Kenyan University Repository"
