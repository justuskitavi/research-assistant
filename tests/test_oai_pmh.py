from pathlib import Path

import httpx
import pytest
import respx

from app.db.models import DocumentType
from app.sources.http import PoliteClient, RobotsDisallowed
from app.sources.oai_pmh import OaiPmhConnector, OaiPmhError, RepositoryConfig, parse_list_records

FIX = Path(__file__).parent / "fixtures" / "oai"
BASE = "https://repo.example.ac.ke/oai/request"


def repo(**kw) -> RepositoryConfig:
    defaults = dict(
        name="example",
        institution="Egerton University",
        country_code="KE",
        base_url=BASE,
        rate_limit_per_sec=0,
        enabled=True,
    )
    return RepositoryConfig(**{**defaults, **kw})


def test_parse_dspace_page():
    page = parse_list_records((FIX / "dspace_page1.xml").read_bytes(), repo())
    assert page.resumption_token == "oai_dc////100"
    assert page.response_date == "2026-11-30T02:00:00Z"
    by_id = {r.source_record_id: r for r in page.records}
    # untitled record skipped; deleted record kept as a tombstone
    assert set(by_id) == {
        "oai:repo.example.ac.ke:123456789/1001",
        "oai:repo.example.ac.ke:123456789/1002",
        "oai:repo.example.ac.ke:123456789/900",
    }

    thesis = by_id["oai:repo.example.ac.ke:123456789/1001"]
    assert thesis.source == "oai:example"
    assert thesis.title.startswith("Effects of Climate Variability")
    assert [a.name for a in thesis.authors] == ["Kamau, John M."]
    assert thesis.abstract.startswith("This study assessed")  # long description, not the thesis note
    assert "2010–2020" in thesis.abstract  # numeric entity decoded
    assert thesis.year == 2022
    assert thesis.document_type == DocumentType.thesis
    assert thesis.keywords == ["Climate variability", "Maize production", "Smallholder farmers"]
    assert thesis.language == "en"
    assert thesis.license == "http://creativecommons.org/licenses/by-nc/4.0/"
    assert thesis.handle == "123456789/1001"
    assert thesis.landing_page_url == "http://hdl.handle.net/123456789/1001"
    assert thesis.pdf_url.endswith("Kamau_MSc_2022.pdf?sequence=1")
    assert thesis.institution == "Egerton University"  # repo config wins over dc:publisher
    assert thesis.department == "Department of Agricultural Economics"
    assert thesis.country_code == "KE"
    assert thesis.raw["rights"]

    article = by_id["oai:repo.example.ac.ke:123456789/1002"]
    assert article.title == "Mobile Money Adoption and Household Welfare & Savings in Rural Kenya"
    assert article.abstract is None  # "Short note." is too short to be an abstract
    assert article.doi == "10.22004/ag.econ.301234"  # from citation string
    assert article.document_type == DocumentType.journal_article
    assert article.year == 2019

    assert by_id["oai:repo.example.ac.ke:123456789/900"].deleted is True


def test_parse_eprints_page():
    page = parse_list_records((FIX / "eprints_page.xml").read_bytes(), repo(institution=None))
    (rec,) = page.records
    assert page.resumption_token is None
    assert rec.pdf_url == "https://eprints.example.ac.ke/4521/1/Musyoka_2018.pdf"
    assert rec.landing_page_url == "https://eprints.example.ac.ke/4521/"
    assert rec.institution == "School of Pure and Applied Sciences"  # falls back to dc:publisher
    assert rec.department == "School of Pure and Applied Sciences"
    assert rec.document_type == DocumentType.thesis


def test_no_records_match_is_empty_page():
    page = parse_list_records((FIX / "no_records.xml").read_bytes(), repo())
    assert page.records == [] and page.resumption_token is None


def test_bad_resumption_token_raises():
    with pytest.raises(OaiPmhError) as exc:
        parse_list_records((FIX / "bad_token.xml").read_bytes(), repo())
    assert exc.value.code == "badResumptionToken"


@respx.mock
async def test_harvest_follows_resumption_tokens_and_sends_from_and_set():
    respx.get("https://repo.example.ac.ke/robots.txt").mock(return_value=httpx.Response(404))
    route = respx.get(BASE).mock(
        side_effect=[
            httpx.Response(200, content=(FIX / "dspace_page1.xml").read_bytes()),
            httpx.Response(200, content=(FIX / "dspace_page2.xml").read_bytes()),
        ]
    )
    async with PoliteClient(backoff_base=0) as client:
        conn = OaiPmhConnector(repo(set="col_1"), client)
        pages = [p async for p in conn.harvest(from_date="2026-01-01T00:00:00Z")]

    assert len(pages) == 2
    assert pages[1].resumption_token is None
    first, second = (dict(c.request.url.params) for c in route.calls)
    assert first == {"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": "2026-01-01", "set": "col_1"}
    assert second == {"verb": "ListRecords", "resumptionToken": "oai_dc////100"}
    ua = route.calls[0].request.headers["User-Agent"]
    assert "ResearchPaperAssistant" in ua and "mailto:" in ua


@respx.mock
async def test_harvest_resumes_from_stored_token():
    respx.get("https://repo.example.ac.ke/robots.txt").mock(return_value=httpx.Response(404))
    route = respx.get(BASE).mock(return_value=httpx.Response(200, content=(FIX / "dspace_page2.xml").read_bytes()))
    async with PoliteClient(backoff_base=0) as client:
        conn = OaiPmhConnector(repo(), client)
        pages = [p async for p in conn.harvest(resumption_token="oai_dc////100")]
    assert len(pages) == 1
    assert dict(route.calls[0].request.url.params) == {"verb": "ListRecords", "resumptionToken": "oai_dc////100"}


@respx.mock
async def test_harvest_retries_on_503_with_retry_after():
    respx.get("https://repo.example.ac.ke/robots.txt").mock(return_value=httpx.Response(404))
    route = respx.get(BASE).mock(
        side_effect=[
            httpx.Response(503, headers={"Retry-After": "0"}),
            httpx.Response(200, content=(FIX / "dspace_page2.xml").read_bytes()),
        ]
    )
    async with PoliteClient(backoff_base=0) as client:
        pages = [p async for p in OaiPmhConnector(repo(), client).harvest()]
    assert route.call_count == 2 and len(pages[0].records) == 1


@respx.mock
async def test_harvest_respects_robots_txt():
    respx.get("https://repo.example.ac.ke/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /oai\n")
    )
    route = respx.get(BASE)
    async with PoliteClient(backoff_base=0) as client:
        with pytest.raises(RobotsDisallowed):
            [p async for p in OaiPmhConnector(repo(), client).harvest()]
    assert not route.called


def test_connector_requires_base_url():
    async def _():
        pass

    with pytest.raises(ValueError):
        OaiPmhConnector(repo(base_url=None), client=None)  # type: ignore[arg-type]
