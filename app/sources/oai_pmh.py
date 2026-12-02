"""Generic OAI-PMH 2.0 harvester for Dublin Core (oai_dc).

Works with DSpace, EPrints and OJS repositories. Supports:
- incremental harvests (`from`, day granularity, which every repository must support),
- sets,
- resumption tokens (stored after every page so an interrupted harvest can resume),
- deleted-record markers,
- per-repository rate limit and robots.txt handling (via PoliteClient).

Spec: http://www.openarchives.org/OAI/openarchivesprotocol.html
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import datetime

from lxml import etree
from pydantic import BaseModel

from app.catalog import normalize as N
from app.db.models import DocumentType
from app.sources.base import Author, HarvestPage, NormalizedRecord, SourceConnector
from app.sources.http import PoliteClient

log = logging.getLogger(__name__)

NS = {
    "oai": "http://www.openarchives.org/OAI/2.0/",
    "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
    "dc": "http://purl.org/dc/elements/1.1/",
}
DC_FIELDS = (
    "title",
    "creator",
    "subject",
    "description",
    "publisher",
    "contributor",
    "date",
    "type",
    "format",
    "identifier",
    "source",
    "language",
    "relation",
    "coverage",
    "rights",
)
# A description shorter than this is treated as a note, not an abstract.
MIN_ABSTRACT_CHARS = 80


class OaiPmhError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"OAI-PMH error {code}: {message}")
        self.code = code


class RepositoryConfig(BaseModel):
    name: str
    institution: str | None = None
    country_code: str | None = None
    base_url: str | None = None
    set: str | None = None
    metadata_prefix: str = "oai_dc"
    rate_limit_per_sec: float = 0.5
    respect_robots: bool = True
    enabled: bool = False
    notes: str | None = None

    @property
    def source_name(self) -> str:
        return f"oai:{self.name}"


def _texts(md: etree._Element, field: str) -> list[str]:
    return [t for t in (N.clean_text(el.text) for el in md.findall(f"dc:{field}", NS)) if t]


def _split_subjects(values: list[str]) -> list[str]:
    seen: dict[str, str] = {}
    for v in values:
        for part in v.split(";"):
            part = part.strip(" .")
            if part and part.lower() not in seen:
                seen[part.lower()] = part
    return list(seen.values())


def _parse_datestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_record(rec: etree._Element, repo: RepositoryConfig) -> NormalizedRecord | None:
    """Map one <record> element to a NormalizedRecord. Returns None if unusable."""
    header = rec.find("oai:header", NS)
    if header is None:
        return None
    identifier = (header.findtext("oai:identifier", namespaces=NS) or "").strip()
    if not identifier:
        return None
    datestamp = _parse_datestamp(header.findtext("oai:datestamp", namespaces=NS))
    if header.get("status") == "deleted":
        return NormalizedRecord(
            source=repo.source_name,
            source_record_id=identifier,
            title="",
            datestamp=datestamp,
            deleted=True,
        )

    md = rec.find("oai:metadata/oai_dc:dc", NS)
    if md is None:
        log.debug("record %s has no oai_dc metadata", identifier)
        return None
    raw = {f: vals for f in DC_FIELDS if (vals := _texts(md, f))}

    titles = raw.get("title", [])
    if not titles:
        log.info("skipping %s: no title", identifier)
        return None

    descriptions = raw.get("description", [])
    abstract_candidates = [d for d in descriptions if len(d) >= MIN_ABSTRACT_CHARS]
    abstract = max(abstract_candidates, key=len) if abstract_candidates else None

    doc_type = N.map_document_type(raw.get("type"))
    if doc_type == DocumentType.other:
        # e.g. "A thesis submitted in partial fulfilment of ..." in dc:description
        hint = N.map_document_type([d for d in descriptions if "thesis" in d.lower()])
        if hint == DocumentType.thesis:
            doc_type = hint

    ids = N.parse_identifiers(raw.get("identifier", []) + raw.get("relation", []))
    institution = repo.institution or (raw.get("publisher") or [None])[0]

    return NormalizedRecord(
        source=repo.source_name,
        source_record_id=identifier,
        title=titles[0],
        authors=[Author(name=c) for c in raw.get("creator", [])],
        abstract=abstract,
        year=N.parse_year(raw.get("date")),
        institution=N.normalize_institution(institution),
        department=N.extract_department(descriptions + raw.get("publisher", []) + raw.get("contributor", [])),
        country_code=repo.country_code,
        document_type=doc_type,
        keywords=_split_subjects(raw.get("subject", [])),
        language=N.normalize_language(raw.get("language")),
        license=N.pick_license(raw.get("rights")),
        doi=ids.doi,
        handle=ids.handle,
        landing_page_url=ids.landing_page_url,
        pdf_url=ids.pdf_url,
        datestamp=datestamp,
        raw=raw,
    )


def parse_list_records(xml: bytes, repo: RepositoryConfig) -> HarvestPage:
    root = etree.fromstring(xml, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    response_date = (root.findtext("oai:responseDate", namespaces=NS) or "").strip() or None
    error = root.find("oai:error", NS)
    if error is not None:
        code = error.get("code", "unknown")
        if code == "noRecordsMatch":
            return HarvestPage(records=[], resumption_token=None, response_date=response_date)
        raise OaiPmhError(code, (error.text or "").strip())

    list_records = root.find("oai:ListRecords", NS)
    if list_records is None:
        raise OaiPmhError("malformed", "response has neither ListRecords nor error")

    records: list[NormalizedRecord] = []
    for rec in list_records.findall("oai:record", NS):
        try:
            parsed = parse_record(rec, repo)
        except Exception:  # one broken record must not kill the harvest
            log.exception("failed to parse a record from %s", repo.name)
            continue
        if parsed is not None:
            records.append(parsed)

    token_el = list_records.find("oai:resumptionToken", NS)
    token = (token_el.text or "").strip() if token_el is not None else ""
    return HarvestPage(records=records, resumption_token=token or None, response_date=response_date)


class OaiPmhConnector(SourceConnector):
    supports_harvest = True
    supports_search = False

    def __init__(self, repo: RepositoryConfig, client: PoliteClient) -> None:
        if not repo.base_url:
            raise ValueError(f"repository {repo.name!r} has no base_url configured")
        self.repo = repo
        self.name = repo.source_name
        self.client = client
        client.set_rate_limit(repo.base_url, repo.rate_limit_per_sec)

    async def _fetch(self, params: dict[str, str]) -> bytes:
        resp = await self.client.get(self.repo.base_url, params=params, check_robots=self.repo.respect_robots)
        resp.raise_for_status()
        return resp.content

    async def harvest(
        self, *, from_date: str | None = None, resumption_token: str | None = None
    ) -> AsyncIterator[HarvestPage]:
        if resumption_token:
            params = {"verb": "ListRecords", "resumptionToken": resumption_token}
        else:
            params = {"verb": "ListRecords", "metadataPrefix": self.repo.metadata_prefix}
            if from_date:
                params["from"] = from_date[:10]  # day granularity is universally supported
            if self.repo.set:
                params["set"] = self.repo.set
        while True:
            page = parse_list_records(await self._fetch(params), self.repo)
            yield page
            if not page.resumption_token:
                return
            # Per spec, a resumptionToken request carries no other arguments.
            params = {"verb": "ListRecords", "resumptionToken": page.resumption_token}

    async def identify(self) -> bytes:
        return await self._fetch({"verb": "Identify"})
