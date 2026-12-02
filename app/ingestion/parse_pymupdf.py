"""Fallback parser using PyMuPDF: text with page numbers plus heuristic section detection.

Headings are lines that are short and either use a larger font than the body text, or
are bold and look like a heading (numbered, ALL CAPS, or a known section name).
Running headers and footers (lines repeated on most pages) and bare page numbers are
removed.
"""

from __future__ import annotations

import re
from collections import Counter

import pymupdf

from app.catalog.normalize import normalize_doi
from app.ingestion.document import Block, ParsedDocument, Reference, Section

KNOWN_HEADINGS = re.compile(
    r"^(abstract|introduction|background|literature review|related work|methodology|methods?|"
    r"materials and methods|research methodology|results?|findings|discussion|"
    r"results and discussion|conclusions?|conclusion and recommendations?|recommendations?|"
    r"summary|acknowledge?ments?|references|bibliography|appendix|appendices|declaration|"
    r"dedication|table of contents|list of (tables|figures|abbreviations))\b",
    re.I,
)
NUMBERED = re.compile(r"^(chapter\s+(\d+|[a-z]+)\b|\d+(\.\d+){0,3}\.?\s+[A-Z]|[IVX]{1,5}\.\s+[A-Z])", re.I)
REFERENCE_HEADINGS = re.compile(r"^(references|bibliography|works cited|literature cited)\b", re.I)
PAGE_NUMBER = re.compile(r"^(page\s*)?[\divxlc]{1,6}$", re.I)
TEXT_PAGE_MIN_CHARS = 50
# Start of a bibliography entry: "[12] ...", or an author-year entry such as
# "Surname, J. M. (2020)" / "Surname, John & Other (2019a)" (APA/Harvard, common in theses).
_REF_START = re.compile(
    r"\s+(?=\[\d{1,3}\]\s)"
    r"|(?<![&,])(?<!and)\s+(?=[A-Z][A-Za-z'\u2019-]+,\s+[A-Z][^()\[\]]{0,80}\(\d{4}[a-z]?\))"
)


def split_references(text: str) -> list[str]:
    return [part.strip() for part in _REF_START.split(text) if part and len(part.strip()) > 15]


def is_scanned(pdf: pymupdf.Document) -> bool:
    """True when most pages have no text layer."""
    if pdf.page_count == 0:
        return False
    text_pages = sum(1 for page in pdf if len(page.get_text("text").strip()) >= TEXT_PAGE_MIN_CHARS)
    return text_pages / pdf.page_count < 0.5


def _lines(pdf: pymupdf.Document):
    """Yield (page_no, text, max_font_size, is_bold) per text line."""
    for pno, page in enumerate(pdf, start=1):
        for block in page.get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                text = " ".join(s["text"].strip() for s in spans)
                size = max(s["size"] for s in spans)
                bold = all(("bold" in s["font"].lower()) or (s["flags"] & 16) for s in spans)
                yield pno, text, size, bold


def _looks_like_heading(text: str, size: float, bold: bool, body_size: float) -> bool:
    words = text.split()
    if not words or len(words) > 14 or len(text) > 120 or text.endswith((",", ";")):
        return False
    if KNOWN_HEADINGS.match(text) and (bold or size > body_size * 1.05 or text.isupper()):
        return True
    if size >= body_size * 1.2 and not text.endswith("."):
        return True
    if bold and (NUMBERED.match(text) or text.isupper()) and not text.endswith("."):
        return True
    return False


def parse_with_pymupdf(data: bytes) -> ParsedDocument:
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        lines = list(_lines(pdf))
        page_count = pdf.page_count
        meta_title = (pdf.metadata or {}).get("title") or ""

    if not lines:
        return ParsedDocument(None, None, [], [], page_count, "pymupdf")

    sizes = Counter()
    for _, text, size, _ in lines:
        sizes[round(size, 1)] += len(text)
    body_size = sizes.most_common(1)[0][0]

    # Running headers/footers: identical short lines on > 40% of pages.
    per_text_pages: dict[str, set[int]] = {}
    for pno, text, _, _ in lines:
        if len(text) < 100:
            per_text_pages.setdefault(text.lower(), set()).add(pno)
    repeated = {t for t, pages in per_text_pages.items() if page_count >= 3 and len(pages) > 0.4 * page_count}

    # Title: PDF metadata if sensible, else the largest text on page 1.
    title = meta_title.strip() if len(meta_title.strip()) > 8 and "microsoft word" not in meta_title.lower() else None
    if title is None:
        first = [(size, text) for pno, text, size, _ in lines if pno == 1 and len(text) > 3]
        if first:
            biggest = max(s for s, _ in first)
            title = " ".join(t for s, t in first if s == biggest)[:300] or None

    sections: list[Section] = [Section(heading="Front matter")]
    paragraph: list[str] = []
    para_page: int | None = None

    def flush():
        nonlocal paragraph, para_page
        if paragraph:
            sections[-1].blocks.append(Block(text=" ".join(paragraph), page=para_page))
        paragraph, para_page = [], None

    for pno, text, size, bold in lines:
        if text.lower() in repeated or PAGE_NUMBER.match(text):
            continue
        if _looks_like_heading(text, size, bold, body_size):
            flush()
            sections.append(Section(heading=text.strip()))
            continue
        if para_page is not None and pno != para_page:
            flush()
        if para_page is None:
            para_page = pno
        # De-hyphenate words split across lines.
        if paragraph and paragraph[-1].endswith("-") and text[:1].islower():
            paragraph[-1] = paragraph[-1][:-1] + text
        else:
            paragraph.append(text)
        if text.endswith((".", "?", "!", ":")) and len(text) < 60:
            flush()  # short line ending a sentence usually ends a paragraph
    flush()

    sections = [s for s in sections if s.blocks]
    abstract = None
    references: list[Reference] = []
    body: list[Section] = []
    for s in sections:
        if s.heading.lower().startswith("abstract") and abstract is None:
            abstract = " ".join(b.text for b in s.blocks)
            body.append(s)
        elif REFERENCE_HEADINGS.match(s.heading):
            for b in s.blocks:
                for entry in split_references(b.text):
                    references.append(Reference(raw_text=entry, doi=normalize_doi(entry)))
        else:
            body.append(s)
    return ParsedDocument(title, abstract, body, references, page_count, "pymupdf")
