"""Semantic Scholar Academic Graph connector (live search only).

Verified 2026-12-02: GET /graph/v1/paper/search with query/fields/offset/limit/year,
key in the `x-api-key` header. Its licence does not say whether results may be stored
(UNVERIFIED), so results are never harvested. A record only reaches our catalog when a
user selects it for ingestion.
"""

from __future__ import annotations

from app.catalog import normalize as N
from app.settings import get_settings
from app.sources.base import Author, NormalizedRecord, SearchFilters, SourceConnector
from app.sources.http import PoliteClient

FIELDS = "title,abstract,year,authors,externalIds,openAccessPdf,url,venue,publicationTypes,journal"


def parse_paper(p: dict) -> NormalizedRecord | None:
    title = N.clean_text(p.get("title"))
    if not title or not p.get("paperId"):
        return None
    oa = p.get("openAccessPdf") or {}
    ext = p.get("externalIds") or {}
    return NormalizedRecord(
        source="semantic_scholar",
        source_record_id=p["paperId"],
        title=title,
        authors=[Author(name=a["name"]) for a in p.get("authors") or [] if a.get("name")],
        abstract=N.clean_text(p.get("abstract")),
        year=p.get("year"),
        document_type=N.map_document_type(p.get("publicationTypes") or []),
        doi=N.normalize_doi(ext.get("DOI")),
        landing_page_url=p.get("url"),
        pdf_url=oa.get("url") or None,
        license=oa.get("license"),
        raw={"venue": p.get("venue"), "externalIds": ext},
    )


class SemanticScholarConnector(SourceConnector):
    name = "semantic_scholar"
    supports_search = True

    def __init__(self, client: PoliteClient) -> None:
        self.client = client
        self.settings = get_settings()
        self.base = self.settings.semantic_scholar_base_url.rstrip("/")
        # New keys start at 1 req/s; unauthenticated traffic shares a throttled pool.
        client.set_rate_limit(self.base, 1.0)

    def _headers(self) -> dict:
        key = self.settings.semantic_scholar_api_key
        return {"x-api-key": key} if key else {}

    async def search(self, query: str, *, filters: SearchFilters, limit: int) -> list[NormalizedRecord]:
        if filters.kenya_only:
            return []  # no institution-country filter available
        params = {"query": query, "limit": str(min(limit, 100)), "fields": FIELDS}
        if filters.year_from or filters.year_to:
            params["year"] = f"{filters.year_from or ''}-{filters.year_to or ''}"
        resp = await self.client.get(f"{self.base}/paper/search", params=params, headers=self._headers())
        resp.raise_for_status()
        return [r for p in resp.json().get("data") or [] if (r := parse_paper(p))]

    async def fetch_record(self, source_record_id: str) -> NormalizedRecord | None:
        resp = await self.client.get(
            f"{self.base}/paper/{source_record_id}", params={"fields": FIELDS}, headers=self._headers()
        )
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return parse_paper(resp.json())
