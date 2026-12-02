"""arXiv API connector (live search only).

Verified 2026-12-02 (https://info.arxiv.org/help/api/user-manual.html and /tou.html):
Atom feed from export.arxiv.org/api/query; at most 1 request every 3 seconds, one
connection at a time. Metadata is CC0; PDFs are copyrighted (we only fetch one on user
selection, for that user's private use).
"""

from __future__ import annotations

import re

from lxml import etree

from app.catalog import normalize as N
from app.db.models import DocumentType
from app.settings import get_settings
from app.sources.base import Author, NormalizedRecord, SearchFilters, SourceConnector
from app.sources.http import PoliteClient

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
}
_ID = re.compile(r"arxiv\.org/abs/(.+?)(v\d+)?$")
_WORD = re.compile(r"[\w-]+", re.UNICODE)


def build_query(query: str, filters: SearchFilters) -> str:
    words = _WORD.findall(query)[:12]
    q = " AND ".join(f"all:{w}" for w in words) or "all:*"
    if filters.year_from or filters.year_to:
        start = f"{filters.year_from or 1991}01010000"
        end = f"{filters.year_to or 2100}12312359"
        q = f"({q}) AND submittedDate:[{start} TO {end}]"
    return q


def parse_feed(xml: bytes) -> list[NormalizedRecord]:
    root = etree.fromstring(xml, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    out = []
    for entry in root.findall("atom:entry", NS):
        raw_id = (entry.findtext("atom:id", namespaces=NS) or "").strip()
        m = _ID.search(raw_id)
        title = N.clean_text(entry.findtext("atom:title", namespaces=NS))
        if not m or not title:
            continue  # arXiv returns an "Error" entry for malformed queries
        pdf = landing = None
        for link in entry.findall("atom:link", NS):
            if link.get("title") == "pdf":
                pdf = link.get("href")
            elif link.get("rel") == "alternate":
                landing = link.get("href")
        journal_ref = entry.findtext("arxiv:journal_ref", namespaces=NS)
        out.append(
            NormalizedRecord(
                source="arxiv",
                source_record_id=m.group(1),
                title=title,
                authors=[
                    Author(name=n)
                    for a in entry.findall("atom:author", NS)
                    if (n := N.clean_text(a.findtext("atom:name", namespaces=NS)))
                ],
                abstract=N.clean_text(entry.findtext("atom:summary", namespaces=NS)),
                year=N.parse_year(entry.findtext("atom:published", namespaces=NS)),
                document_type=DocumentType.journal_article if journal_ref else DocumentType.other,
                keywords=[c.get("term") for c in entry.findall("atom:category", NS) if c.get("term")],
                doi=N.normalize_doi(entry.findtext("arxiv:doi", namespaces=NS)),
                landing_page_url=landing or raw_id,
                pdf_url=pdf,
                raw={"journal_ref": journal_ref},
            )
        )
    return out


class ArxivConnector(SourceConnector):
    name = "arxiv"
    supports_search = True

    def __init__(self, client: PoliteClient) -> None:
        self.client = client
        self.url = get_settings().arxiv_base_url
        client.set_rate_limit(self.url, 1 / 3)  # ToU: max 1 request / 3 s

    async def search(self, query: str, *, filters: SearchFilters, limit: int) -> list[NormalizedRecord]:
        if filters.kenya_only:
            return []
        params = {
            "search_query": build_query(query, filters),
            "start": "0",
            "max_results": str(min(limit, 100)),
            "sortBy": "relevance",
        }
        resp = await self.client.get(self.url, params=params)
        resp.raise_for_status()
        return parse_feed(resp.content)

    async def fetch_record(self, source_record_id: str) -> NormalizedRecord | None:
        resp = await self.client.get(self.url, params={"id_list": source_record_id})
        resp.raise_for_status()
        recs = parse_feed(resp.content)
        return recs[0] if recs else None
