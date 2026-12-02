"""Field-level cleaning shared by all connectors.

Dublin Core from DSpace/EPrints is messy: dc:identifier mixes URLs, handles, DOIs and
citation strings; dc:date holds several dates (issued, accessioned, available); dc:type
and dc:language use many spellings. Everything here is pure and unit-tested.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

from app.db.models import DocumentType

_WS = re.compile(r"\s+")
_TAGS = re.compile(r"<[^>]+>")
_DOI = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.IGNORECASE)
_HANDLE_URL = re.compile(r"hdl\.handle\.net/(\d+(?:\.\d+)*/[^\s?#]+)", re.IGNORECASE)
_HANDLE_PATH = re.compile(r"/handle/(\d+(?:\.\d+)*/\d+)")
_HANDLE_BARE = re.compile(r"^(?:hdl:|handle:)?\s*(\d+(?:\.\d+)*/\d+)$", re.IGNORECASE)
_YEAR = re.compile(r"(?<!\d)(1[89]\d{2}|20\d{2})(?!\d)")
_URL = re.compile(r"^https?://", re.IGNORECASE)
_DEPARTMENT = re.compile(r"\b((?:Department|Dept\.?|School|Faculty|Institute|Centre|Center) of [A-Z][\w &'-]{2,80})")


def clean_text(value: str | None) -> str | None:
    """Unescape entities, strip tags, collapse whitespace. Empty -> None."""
    if value is None:
        return None
    text = html.unescape(_TAGS.sub(" ", value))
    text = _WS.sub(" ", text).strip()
    return text or None


def _fold(value: str) -> str:
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    value = value.lower()
    value = re.sub(r"[^\w\s]", " ", value)
    return _WS.sub(" ", value).strip()


def normalize_title(title: str) -> str:
    return _fold(title)


def author_family_name(name: str) -> str | None:
    """'Kamau, John M.' -> 'kamau'; 'John M. Kamau' -> 'kamau'."""
    name = clean_text(name) or ""
    if not name:
        return None
    family = name.split(",")[0] if "," in name else name.split()[-1]
    folded = _fold(family)
    return folded or None


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    match = _DOI.search(unquote(value))
    if not match:
        return None
    doi = match.group(0).rstrip(".,;)]}'\"")
    return doi.lower()


def parse_year(values: list[str] | str | None, *, now: datetime | None = None) -> int | None:
    """Pick a plausible publication year.

    DSpace emits several dc:date values (issued, accessioned, available); accession dates
    are later than issue dates, so the earliest plausible year wins.
    """
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    max_year = (now or datetime.now(UTC)).year + 1
    years = [
        int(m.group(1)) for v in values if v for m in [_YEAR.search(v)] if m and 1800 <= int(m.group(1)) <= max_year
    ]
    return min(years) if years else None


_TYPE_RULES: list[tuple[re.Pattern[str], DocumentType]] = [
    (re.compile(r"thesis|dissertation|masters?|doctoral|phd|project report", re.I), DocumentType.thesis),
    (re.compile(r"conference|proceeding|workshop|symposium", re.I), DocumentType.conference_paper),
    (re.compile(r"article|journal|paper", re.I), DocumentType.journal_article),
]


def map_document_type(values: list[str] | str | None) -> DocumentType:
    if not values:
        return DocumentType.other
    if isinstance(values, str):
        values = [values]
    for pattern, doc_type in _TYPE_RULES:
        if any(v and pattern.search(v) for v in values):
            return doc_type
    return DocumentType.other


_LANGUAGES = {
    "en": "en",
    "eng": "en",
    "english": "en",
    "en_us": "en",
    "en_gb": "en",
    "en-us": "en",
    "sw": "sw",
    "swa": "sw",
    "swahili": "sw",
    "kiswahili": "sw",
    "fr": "fr",
    "fre": "fr",
    "fra": "fr",
    "french": "fr",
    "pt": "pt",
    "por": "pt",
    "portuguese": "pt",
    "ar": "ar",
    "ara": "ar",
    "arabic": "ar",
    "de": "de",
    "ger": "de",
    "deu": "de",
    "german": "de",
    "es": "es",
    "spa": "es",
    "spanish": "es",
}


def normalize_language(values: list[str] | str | None) -> str | None:
    if not values:
        return None
    if isinstance(values, str):
        values = [values]
    for v in values:
        key = (v or "").strip().lower()
        if key in _LANGUAGES:
            return _LANGUAGES[key]
        short = key.replace("-", "_").split("_")[0]
        if short in _LANGUAGES:
            return _LANGUAGES[short]
    return None


def pick_license(values: list[str] | None) -> str | None:
    """Prefer a license URL (e.g. creativecommons.org), else the first rights statement."""
    cleaned = [c for c in (clean_text(v) for v in values or []) if c]
    for v in cleaned:
        if "creativecommons.org" in v.lower() or "opensource.org" in v.lower():
            return v
    return cleaned[0] if cleaned else None


def extract_department(values: list[str]) -> str | None:
    for v in values:
        if not v:
            continue
        m = _DEPARTMENT.search(v)
        if m:
            return m.group(1).strip(" ,.")
    return None


# ---------------------------------------------------------------------------
# dc:identifier / dc:relation parsing
# ---------------------------------------------------------------------------


@dataclass
class ParsedIdentifiers:
    doi: str | None = None
    handle: str | None = None
    landing_page_url: str | None = None
    pdf_url: str | None = None
    other_urls: list[str] = field(default_factory=list)


def _looks_like_pdf(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return (
        path.endswith(".pdf")
        or "/bitstream/" in path
        or "/bitstreams/" in path
        or path.rstrip("/").endswith("/download")
    )


def _looks_like_landing(url: str) -> bool:
    lower = url.lower()
    return "/handle/" in lower or "hdl.handle.net" in lower or "/items/" in lower or "/eprint/" in lower


def parse_identifiers(values: list[str]) -> ParsedIdentifiers:
    """Split a bag of dc:identifier (and dc:relation) values into typed identifiers."""
    out = ParsedIdentifiers()
    urls: list[str] = []
    for raw in values:
        v = (raw or "").strip()
        if not v:
            continue
        if out.doi is None and (v.lower().startswith(("doi:", "10.")) or "doi.org/" in v.lower()):
            out.doi = normalize_doi(v)
        if out.handle is None:
            m = _HANDLE_URL.search(v) or _HANDLE_PATH.search(v) or _HANDLE_BARE.match(v)
            if m:
                out.handle = m.group(1)
        if _URL.match(v) and " " not in v:
            if "doi.org/" in v.lower():
                continue  # DOI resolver URL: kept as doi, not as landing page
            urls.append(v)
        elif out.doi is None:
            # Citation strings sometimes embed a DOI.
            out.doi = normalize_doi(v) if "10." in v else None

    for u in urls:
        if out.pdf_url is None and _looks_like_pdf(u):
            out.pdf_url = u
        elif out.landing_page_url is None and _looks_like_landing(u):
            out.landing_page_url = u
        else:
            out.other_urls.append(u)
    if out.landing_page_url is None:
        rest = [u for u in out.other_urls if not _looks_like_pdf(u)]
        if rest:
            out.landing_page_url = rest[0]
            out.other_urls.remove(rest[0])
    if out.landing_page_url is None and out.handle:
        out.landing_page_url = f"https://hdl.handle.net/{out.handle}"
    return out


# ---------------------------------------------------------------------------
# Institutions
# ---------------------------------------------------------------------------


@lru_cache
def _institution_aliases(path: str) -> dict[str, str]:
    p = Path(path)
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text()) or {}
    aliases: dict[str, str] = {}
    for entry in data.get("institutions", []):
        canonical = entry["name"]
        aliases[_fold(canonical)] = canonical
        for alias in entry.get("aliases", []):
            aliases[_fold(alias)] = canonical
    return aliases


def normalize_institution(name: str | None, aliases_path: str | None = None) -> str | None:
    """Canonical institution name via config/institutions.yaml aliases, else tidied input."""
    name = clean_text(name)
    if not name:
        return None
    if aliases_path is None:
        from app.settings import get_settings

        aliases_path = str(get_settings().institutions_config)
    aliases = _institution_aliases(aliases_path)
    folded = _fold(name)
    if folded in aliases:
        return aliases[folded]
    # Strip common noise like "(Kenya)" or trailing ", Kenya" before a second lookup.
    trimmed = _fold(re.sub(r"[,(]\s*kenya\)?\s*$", "", name, flags=re.I))
    if trimmed in aliases:
        return aliases[trimmed]
    return name


def institution_key(name: str | None) -> str | None:
    return _fold(name) if name else None
