"""CORE API v3 connector: harvests works from Kenyan data providers. DISABLED BY DEFAULT.

Enable with CORE_ENABLED=true and CORE_API_KEY, but only after contacting CORE about
licensing: their terms single out services that duplicate CORE search/discovery
(docs/EXTERNAL_APIS.md).

Verified 2026-12-02: /v3/search/data-providers, /v3/search/works with q/limit/offset,
Bearer key, results capped at 10,000 per query.
TODO(verify): the exact query syntax `location.countryCode:ke` and `dataProviders:<id>`
(taken from the docs' examples), and whether responses use snake_case or camelCase field
names. Both spellings are handled below.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from app.catalog import normalize as N
from app.settings import get_settings
from app.sources.base import Author, HarvestPage, NormalizedRecord, SourceConnector
from app.sources.http import PoliteClient

PAGE = 100


def _get(d: dict, *keys):
    for k in keys:
        if d.get(k) not in (None, "", []):
            return d[k]
    return None


def parse_work(w: dict, country_code: str | None) -> NormalizedRecord | None:
    title = N.clean_text(w.get("title"))
    if not title or w.get("id") is None:
        return None
    providers = _get(w, "dataProviders", "data_providers") or []
    authors = [
        Author(name=a["name"] if isinstance(a, dict) else str(a))
        for a in w.get("authors") or []
        if (a.get("name") if isinstance(a, dict) else a)
    ]
    links = w.get("links") or []
    landing = next((link.get("url") for link in links if link.get("type") == "display"), None)
    return NormalizedRecord(
        source="core",
        source_record_id=str(w["id"]),
        title=title,
        authors=authors,
        abstract=N.clean_text(w.get("abstract")),
        year=_get(w, "yearPublished", "year_published"),
        institution=N.normalize_institution(
            (providers[0].get("name") if providers and isinstance(providers[0], dict) else None) or w.get("publisher")
        ),
        country_code=country_code,
        document_type=N.map_document_type(_get(w, "documentType", "document_type")),
        language=N.normalize_language(
            (w.get("language") or {}).get("code") if isinstance(w.get("language"), dict) else w.get("language")
        ),
        doi=N.normalize_doi(w.get("doi")),
        landing_page_url=landing,
        pdf_url=_get(w, "downloadUrl", "download_url"),
        raw={"id": w.get("id"), "dataProviders": providers},
    )


class CoreConnector(SourceConnector):
    name = "core"
    supports_harvest = True
    resumable = False

    def __init__(self, client: PoliteClient, country_code: str = "KE") -> None:
        s = get_settings()
        if not (s.core_enabled and s.core_api_key):
            raise RuntimeError("CORE connector requires CORE_ENABLED=true and CORE_API_KEY")
        self.client = client
        self.base = s.core_base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {s.core_api_key}"}
        self.country_code = country_code
        client.set_rate_limit(self.base, 0.4)  # registered personal tier: 25 tokens/minute

    async def _provider_ids(self) -> list[int]:
        resp = await self.client.get(
            f"{self.base}/search/data-providers",
            params={"q": f"location.countryCode:{self.country_code.lower()}", "limit": "100"},
            headers=self.headers,
        )
        resp.raise_for_status()
        return [p["id"] for p in resp.json().get("results", []) if p.get("id") is not None]

    async def harvest(
        self, *, from_date: str | None = None, resumption_token: str | None = None
    ) -> AsyncIterator[HarvestPage]:
        for provider_id in await self._provider_ids():
            offset = 0
            while offset < 10_000:  # API cap per query
                resp = await self.client.get(
                    f"{self.base}/search/works",
                    params={"q": f"dataProviders:{provider_id}", "limit": str(PAGE), "offset": str(offset)},
                    headers=self.headers,
                )
                resp.raise_for_status()
                results = resp.json().get("results", [])
                records = [r for w in results if (r := parse_work(w, self.country_code))]
                offset += PAGE
                more = len(results) == PAGE
                yield HarvestPage(records=records, resumption_token=f"{provider_id}:{offset}" if more else None)
                if not more:
                    break
