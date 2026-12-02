"""OpenAlex connector: live search, plus a harvest of works with Kenyan institutions.

Facts verified against help.openalex.org on 2026-12-02 (see docs/EXTERNAL_APIS.md):
- `search=` text search; `filter=authorships.institutions.country_code:KE`
- cursor paging (`cursor=*` -> meta.next_cursor) requires an API key
- abstracts only as `abstract_inverted_index`
- key via `api_key` query param; budget-priced usage (search is about 10x a filter query)

TODO(verify): `from_publication_date` / `to_publication_date` filter names. The live
list is at https://api.openalex.org/properties/works.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from app.catalog import normalize as N
from app.settings import get_settings
from app.sources.base import Author, HarvestPage, NormalizedRecord, SearchFilters, SourceConnector
from app.sources.http import PoliteClient

log = logging.getLogger(__name__)

KENYA_FILTER = "authorships.institutions.country_code:KE"


def rebuild_abstract(inverted: dict[str, list[int]] | None) -> str | None:
    if not inverted:
        return None
    positions: dict[int, str] = {}
    for word, idxs in inverted.items():
        for i in idxs:
            positions[i] = word
    return " ".join(positions[i] for i in sorted(positions)) or None


def _short_id(openalex_id: str) -> str:
    return openalex_id.rstrip("/").rsplit("/", 1)[-1]


def parse_work(work: dict, local_countries: list[str]) -> NormalizedRecord | None:
    title = N.clean_text(work.get("title") or work.get("display_name"))
    if not title or not work.get("id"):
        return None
    authors: list[Author] = []
    countries: list[str] = []
    institutions: list[str] = []
    for a in work.get("authorships") or []:
        insts = a.get("institutions") or []
        name = (a.get("author") or {}).get("display_name") or a.get("raw_author_name")
        if name:
            authors.append(Author(name=name, affiliation=(insts[0].get("display_name") if insts else None)))
        for inst in insts:
            if inst.get("country_code"):
                countries.append(inst["country_code"].upper())
            if inst.get("display_name"):
                institutions.append(inst["display_name"])
    local = [c for c in countries if c in {x.upper() for x in local_countries}]
    country = local[0] if local else (countries[0] if countries else None)
    # Prefer an institution from a local country for display/filtering.
    institution = None
    for a in work.get("authorships") or []:
        for inst in a.get("institutions") or []:
            if institution is None and (inst.get("country_code") or "").upper() == country:
                institution = inst.get("display_name")
    institution = institution or (institutions[0] if institutions else None)

    primary = work.get("primary_location") or {}
    best_oa = work.get("best_oa_location") or {}
    open_access = work.get("open_access") or {}
    keywords = [k.get("display_name") for k in work.get("keywords") or [] if k.get("display_name")]

    return NormalizedRecord(
        source="openalex",
        source_record_id=_short_id(work["id"]),
        title=title,
        authors=authors,
        abstract=N.clean_text(rebuild_abstract(work.get("abstract_inverted_index"))),
        year=work.get("publication_year"),
        institution=N.normalize_institution(institution),
        country_code=country,
        document_type=N.map_document_type(work.get("type")),
        keywords=keywords,
        language=N.normalize_language(work.get("language")),
        license=best_oa.get("license") or primary.get("license"),
        doi=N.normalize_doi(work.get("doi")),
        landing_page_url=primary.get("landing_page_url") or best_oa.get("landing_page_url"),
        pdf_url=best_oa.get("pdf_url") or primary.get("pdf_url"),
        raw={"id": work.get("id"), "type": work.get("type"), "oa_url": open_access.get("oa_url")},
    )


class OpenAlexConnector(SourceConnector):
    name = "openalex"
    supports_search = True
    supports_harvest = True
    resumable = False

    def __init__(self, client: PoliteClient) -> None:
        self.client = client
        self.settings = get_settings()
        self.base = self.settings.openalex_base_url.rstrip("/")
        client.set_rate_limit(self.base, 8.0)  # under the 10 req/s keyless limit

    def _params(self, extra: dict) -> dict:
        params = dict(extra)
        if self.settings.openalex_api_key:
            params["api_key"] = self.settings.openalex_api_key
        return params

    @staticmethod
    def _filter(filters: SearchFilters | None, kenya: bool) -> str | None:
        parts = []
        if kenya:
            parts.append(KENYA_FILTER)
        if filters and filters.year_from:
            parts.append(f"from_publication_date:{filters.year_from}-01-01")
        if filters and filters.year_to:
            parts.append(f"to_publication_date:{filters.year_to}-12-31")
        return ",".join(parts) or None

    async def search(self, query: str, *, filters: SearchFilters, limit: int) -> list[NormalizedRecord]:
        params = {"search": query, "per_page": str(min(limit, 100))}
        if f := self._filter(filters, filters.kenya_only):
            params["filter"] = f
        resp = await self.client.get(f"{self.base}/works", params=self._params(params))
        resp.raise_for_status()
        out = []
        for work in resp.json().get("results", []):
            if rec := parse_work(work, self.settings.local_country_codes):
                out.append(rec)
        return out

    async def fetch_record(self, source_record_id: str) -> NormalizedRecord | None:
        resp = await self.client.get(f"{self.base}/works/{source_record_id}", params=self._params({}))
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return parse_work(resp.json(), self.settings.local_country_codes)

    async def harvest(
        self, *, from_date: str | None = None, resumption_token: str | None = None
    ) -> AsyncIterator[HarvestPage]:
        """Full refresh of works with a Kenyan-institution author (cursor paging; needs a key).

        At about 100 works per call priced as list/filter queries, this costs very little
        of the daily budget, so it does a full refresh rather than relying on
        update-date filters.
        """
        if not self.settings.openalex_api_key:
            raise RuntimeError("OpenAlex harvest needs OPENALEX_API_KEY (cursor paging requires a key)")
        cursor = resumption_token or "*"
        while True:
            params = self._params({"filter": KENYA_FILTER, "per_page": "100", "cursor": cursor})
            resp = await self.client.get(f"{self.base}/works", params=params)
            resp.raise_for_status()
            data = resp.json()
            records = [r for w in data.get("results", []) if (r := parse_work(w, self.settings.local_country_codes))]
            cursor = (data.get("meta") or {}).get("next_cursor")
            if not data.get("results"):
                cursor = None
            yield HarvestPage(records=records, resumption_token=cursor)
            if not cursor:
                return
