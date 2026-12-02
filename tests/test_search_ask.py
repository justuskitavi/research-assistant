import asyncio

from app.catalog.service import embed_pending, upsert_record
from app.db.models import DocumentType
from app.providers.embeddings import HashEmbeddingProvider
from app.settings import get_settings
from app.sources.base import Author, NormalizedRecord, SearchFilters, SourceConnector
from tests.pdfs import make_paper_pdf


class FakeLive(SourceConnector):
    supports_search = True

    def __init__(self, name, records=None, error=None, delay=0.0):
        self.name, self.records, self.error, self.delay = name, records or [], error, delay
        self.calls = []

    async def search(self, query, *, filters: SearchFilters, limit):
        self.calls.append((query, filters))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.records


def rec(source, rid, title, **kw):
    return NormalizedRecord(
        source=source, source_record_id=rid, title=title, authors=kw.pop("authors", [Author(name="Doe, J")]), **kw
    )


async def seed_catalog(harness):
    records = [
        rec(
            "oai:egerton",
            "1",
            "Maize yield response to rainfall variability in Nakuru",
            abstract="Smallholder maize yields and rainfall in Kenya.",
            year=2022,
            country_code="KE",
            institution="Egerton University",
            document_type=DocumentType.thesis,
            doi="10.1111/ke.1",
        ),
        rec(
            "oai:mak",
            "2",
            "Maize rainfall adaptation among Ugandan farmers",
            abstract="Rainfall and maize yields in Uganda.",
            year=2019,
            country_code="UG",
            institution="Makerere University",
            document_type=DocumentType.journal_article,
        ),
        rec(
            "openalex",
            "W1",
            "Global maize yield and rainfall trends",
            abstract="Maize yields worldwide under rainfall change.",
            year=2021,
            country_code="US",
            doi="10.2222/global.1",
        ),
        rec(
            "oai:egerton",
            "3",
            "Dairy goat breeding in Meru",
            abstract="Goats.",
            year=2015,
            country_code="KE",
            institution="Egerton University",
        ),
    ]
    async with harness.session_factory() as s:
        for r in records:
            await upsert_record(s, r, local_countries=get_settings().local_country_codes)
        await embed_pending(s, HashEmbeddingProvider(384))
        await s.commit()


def override_live(harness, connectors):
    from app.api.deps import get_live_connectors

    harness.app.dependency_overrides[get_live_connectors] = lambda: connectors


async def test_search_groups_local_and_international_with_partial_failure(harness, make_user, monkeypatch):
    _, token = await make_user()
    await seed_catalog(harness)
    monkeypatch.setattr(get_settings(), "live_search_timeout_seconds", 0.3)
    live_ok = FakeLive(
        "openalex",
        [
            rec("openalex", "W1", "Global maize yield and rainfall trends", doi="10.2222/global.1", year=2021),  # dup
            rec("openalex", "W2", "Maize yields in Kisumu under rainfall shocks", year=2020, country_code="KE"),
            rec(
                "openalex",
                "W3",
                "Rainfall and maize in Brazil",
                year=2018,
                country_code="BR",
                pdf_url="https://x.org/br.pdf",
            ),
        ],
    )
    broken = FakeLive("semantic_scholar", error=RuntimeError("boom"))
    slow = FakeLive("arxiv", [rec("arxiv", "a1", "Too late")], delay=2)
    override_live(harness, [live_ok, broken, slow])

    r = await harness.client.post(
        "/search", headers=harness.auth(token), json={"query": "maize rainfall", "page_size": 10}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    local_titles = [i["title"] for i in body["local"]["items"]]
    intl_titles = [i["title"] for i in body["international"]["items"]]

    assert "Maize yield response to rainfall variability in Nakuru" in local_titles
    assert "Maize rainfall adaptation among Ugandan farmers" in local_titles  # East Africa = local
    assert "Maize yields in Kisumu under rainfall shocks" in local_titles  # live KE result -> local
    assert "Dairy goat breeding in Meru" not in local_titles + intl_titles
    assert intl_titles.count("Global maize yield and rainfall trends") == 1  # deduped by DOI
    glob = next(i for i in body["international"]["items"] if i["title"].startswith("Global"))
    assert {s["source"] for s in glob["sources"]} == {"openalex"}
    assert glob["catalog_paper_id"] is not None
    brazil = next(i for i in body["international"]["items"] if "Brazil" in i["title"])
    assert brazil["ingest_ref"] == {"catalog_paper_id": None, "source": "openalex", "source_record_id": "W3"}

    failed = {f["source"]: f["reason"] for f in body["sources_failed"]}
    assert failed["semantic_scholar"].startswith("RuntimeError") and failed["arxiv"] == "timeout"
    assert body["sources_queried"] == ["catalog", "openalex", "semantic_scholar", "arxiv"]
    assert all(i["source"] for i in body["local"]["items"] + body["international"]["items"])


async def test_local_boost_affects_combined_ranking(harness, make_user, monkeypatch):
    _, token = await make_user()
    await seed_catalog(harness)
    s = get_settings()
    q = {"query": "maize rainfall", "include_live": False, "page_size": 3}

    monkeypatch.setattr(s, "local_boost", 100.0)
    boosted = (await harness.client.post("/search", headers=harness.auth(token), json=q)).json()
    monkeypatch.setattr(s, "local_boost", 0.001)
    suppressed = (await harness.client.post("/search", headers=harness.auth(token), json=q)).json()
    # The international paper is a strong match; the boost alone decides who leads.
    assert [i["is_local"] for i in boosted["combined_top"][:2]] == [True, True]
    assert suppressed["combined_top"][0]["is_local"] is False
    # Groups are unaffected by the boost.
    assert boosted["local"] == suppressed["local"]


async def test_kenya_only_and_filters_and_pagination(harness, make_user):
    _, token = await make_user()
    await seed_catalog(harness)
    live = FakeLive(
        "openalex",
        [
            rec("openalex", "W9", "Maize in Kericho", country_code="KE", year=2020),
            rec("openalex", "W8", "Maize in Peru", country_code="PE", year=2020),
        ],
    )
    override_live(harness, [live])
    r = (
        await harness.client.post(
            "/search", headers=harness.auth(token), json={"query": "maize rainfall", "filters": {"kenya_only": True}}
        )
    ).json()
    titles = [i["title"] for i in r["local"]["items"]]
    assert "Maize rainfall adaptation among Ugandan farmers" not in titles
    assert "Maize in Kericho" in titles and r["international"]["items"] == []
    assert live.calls[0][1].kenya_only is True  # passed down to live connectors

    r = (
        await harness.client.post(
            "/search",
            headers=harness.auth(token),
            json={
                "query": "maize rainfall",
                "include_live": False,
                "filters": {"document_types": ["thesis"], "year_from": 2020},
            },
        )
    ).json()
    assert [i["title"] for i in r["local"]["items"]] == ["Maize yield response to rainfall variability in Nakuru"]

    r = (
        await harness.client.post(
            "/search",
            headers=harness.auth(token),
            json={"query": "maize rainfall", "include_live": False, "page_size": 1, "page": 2},
        )
    ).json()
    assert r["local"]["page"] == 2 and len(r["local"]["items"]) == 1 and r["local"]["has_more"] is False

    r = (
        await harness.client.post(
            "/search",
            headers=harness.auth(token),
            json={"query": "maize", "include_live": False, "filters": {"institutions": ["egerton univ."]}},
        )
    ).json()
    assert {i["institution"] for i in r["local"]["items"]} == {"Egerton University"}


async def _ready_doc(harness, token):
    r = await harness.client.post(
        "/papers/upload", headers=harness.auth(token), files={"file": ("p.pdf", make_paper_pdf(), "application/pdf")}
    )
    await harness.run_jobs()
    return r.json()["document"]["id"]


async def test_ask_answers_with_citations_from_own_papers(harness, make_user):
    _, token = await make_user()
    doc_id = await _ready_doc(harness, token)
    r = await harness.client.post(
        "/ask",
        headers=harness.auth(token),
        json={"question": "How much did a fall in seasonal rainfall reduce maize yields?"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answered"] is True and body["citations"]
    c = body["citations"][0]
    assert c["document_id"] == doc_id and c["title"].startswith("Rainfall Variability")
    assert c["section"] and c["page_start"] is not None
    prompt = harness.llm.calls[-1]["user"]
    assert "Question: How much did a fall" in prompt and "[1]" in prompt
    assert "ONLY the numbered" in harness.llm.calls[-1]["system"]


async def test_ask_says_so_when_nothing_relevant(harness, make_user):
    _, token = await make_user()
    await _ready_doc(harness, token)
    calls = len(harness.llm.calls)
    r = (
        await harness.client.post(
            "/ask",
            headers=harness.auth(token),
            json={"question": "quantum chromodynamics lattice gauge symmetry breaking"},
        )
    ).json()
    assert r["answered"] is False and r["citations"] == []
    assert "couldn't find anything relevant" in r["answer"]
    assert len(harness.llm.calls) == calls  # LLM never called


async def test_ask_cannot_use_another_users_papers(harness, make_user):
    _, alice = await make_user()
    _, bob = await make_user()
    alice_doc = await _ready_doc(harness, alice)
    for payload in (
        {"question": "How much did rainfall reduce maize yields?"},
        {"question": "How much did rainfall reduce maize yields?", "paper_ids": [alice_doc]},
    ):
        r = (await harness.client.post("/ask", headers=harness.auth(bob), json=payload)).json()
        assert r["answered"] is False and r["citations"] == []


async def test_ask_restricted_to_paper_ids(harness, make_user):
    _, token = await make_user()
    await _ready_doc(harness, token)
    other = "00000000-0000-0000-0000-000000000001"
    r = (
        await harness.client.post(
            "/ask",
            headers=harness.auth(token),
            json={"question": "How much did rainfall reduce maize yields?", "paper_ids": [other]},
        )
    ).json()
    assert r["answered"] is False


async def test_ask_llm_errors_map_to_http(harness, make_user):
    from app.providers.llm import LLMError, get_llm_provider

    class Down:
        async def complete(self, **_):
            raise LLMError("LLM rate limited", retryable=True)

    _, token = await make_user()
    await _ready_doc(harness, token)
    harness.app.dependency_overrides[get_llm_provider] = lambda: Down()
    r = await harness.client.post(
        "/ask", headers=harness.auth(token), json={"question": "How much did rainfall reduce maize yields?"}
    )
    assert r.status_code == 503
