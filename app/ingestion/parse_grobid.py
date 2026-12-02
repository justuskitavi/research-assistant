"""GROBID parser: structured TEI with sections, abstract, references and page coordinates.

Verified 2026-12-02 (grobid.readthedocs.io): POST /api/processFulltextDocument, with
multipart field `input`, returns TEI. With `segmentSentences=1` and `teiCoordinates=s`,
every <s> carries coords="page,x,y,w,h;...", which is used to recover page numbers.
HTTP 503 means the server is busy, so the request is retried.
"""

from __future__ import annotations

import asyncio
import logging

import httpx
from lxml import etree

from app.catalog.normalize import clean_text, normalize_doi
from app.ingestion.document import Block, ParsedDocument, Reference, Section

log = logging.getLogger(__name__)
TEI = {"tei": "http://www.tei-c.org/ns/1.0"}


class GrobidUnavailable(Exception):
    pass


def _page_of(el: etree._Element) -> int | None:
    coords = el.get("coords")
    if not coords:
        return None
    try:
        return int(coords.split(";")[0].split(",")[0])
    except ValueError:
        return None


def _text(el: etree._Element) -> str:
    return clean_text(" ".join(el.itertext())) or ""


def _paragraph_blocks(p: etree._Element, last_page: int | None) -> tuple[list[Block], int | None]:
    """Split a <p> into blocks per page, using sentence coordinates."""
    sentences = p.findall("tei:s", TEI)
    if not sentences:
        text = _text(p)
        return ([Block(text, last_page)] if text else []), last_page
    blocks: list[Block] = []
    current: list[str] = []
    current_page = None
    for s in sentences:
        page = _page_of(s) or last_page
        text = _text(s)
        if not text:
            continue
        if current and page != current_page:
            blocks.append(Block(" ".join(current), current_page))
            current = []
        current_page = page
        last_page = page
        current.append(text)
    if current:
        blocks.append(Block(" ".join(current), current_page))
    return blocks, last_page


def parse_tei(tei: bytes, page_count: int) -> ParsedDocument:
    root = etree.fromstring(tei, parser=etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
    title_el = root.find(".//tei:teiHeader/tei:fileDesc/tei:titleStmt/tei:title", TEI)
    title = _text(title_el) if title_el is not None else None

    abstract_el = root.find(".//tei:teiHeader/tei:profileDesc/tei:abstract", TEI)
    abstract = None
    sections: list[Section] = []
    last_page: int | None = 1
    if abstract_el is not None:
        abs_section = Section(heading="Abstract")
        for p in abstract_el.iter("{http://www.tei-c.org/ns/1.0}p"):
            blocks, last_page = _paragraph_blocks(p, last_page)
            abs_section.blocks.extend(blocks)
        abstract = " ".join(b.text for b in abs_section.blocks) or None
        if abs_section.blocks:
            sections.append(abs_section)

    body = root.find(".//tei:text/tei:body", TEI)
    if body is not None:
        for div in body.findall("tei:div", TEI):
            head = div.find("tei:head", TEI)
            heading = _text(head) if head is not None else ""
            if head is not None and head.get("n"):
                heading = f"{head.get('n')} {heading}".strip()
            if head is not None:
                last_page = _page_of(head) or last_page
            section = Section(heading=heading or (sections[-1].heading if sections else "Body"))
            for p in div.findall("tei:p", TEI):
                blocks, last_page = _paragraph_blocks(p, last_page)
                section.blocks.extend(blocks)
            if section.blocks:
                if not heading and sections and sections[-1].heading == section.heading:
                    sections[-1].blocks.extend(section.blocks)
                else:
                    sections.append(section)

    references: list[Reference] = []
    for bibl in root.findall(".//tei:text/tei:back//tei:listBibl/tei:biblStruct", TEI):
        raw = bibl.find("tei:note[@type='raw_reference']", TEI)
        text = _text(raw) if raw is not None else _text(bibl)
        doi_el = bibl.find(".//tei:idno[@type='DOI']", TEI)
        if text:
            references.append(Reference(raw_text=text, doi=normalize_doi(doi_el.text if doi_el is not None else text)))

    return ParsedDocument(title or None, abstract, sections, references, page_count, "grobid")


async def parse_with_grobid(
    data: bytes,
    page_count: int,
    *,
    base_url: str,
    timeout: float,
    transport: httpx.AsyncBaseTransport | None = None,
    retries: int = 3,
) -> ParsedDocument:
    url = f"{base_url.rstrip('/')}/api/processFulltextDocument"
    form = {
        "segmentSentences": "1",
        "teiCoordinates": ["s", "head"],  # repeated form field
        "includeRawCitations": "1",
        "consolidateHeader": "0",  # no external metadata lookups
        "consolidateCitations": "0",
    }
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        for attempt in range(retries + 1):
            try:
                resp = await client.post(url, data=form, files={"input": ("paper.pdf", data, "application/pdf")})
            except httpx.HTTPError as exc:
                raise GrobidUnavailable(f"GROBID request failed: {exc}") from exc
            if resp.status_code == 503 and attempt < retries:
                await asyncio.sleep(5 * (attempt + 1))
                continue
            if resp.status_code != 200:
                raise GrobidUnavailable(f"GROBID returned HTTP {resp.status_code}")
            return parse_tei(resp.content, page_count)
    raise GrobidUnavailable("GROBID busy")
