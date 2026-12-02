from pathlib import Path

import httpx
import pymupdf
import pytest
import respx

from app.ingestion.chunk import chunk_document, count_tokens
from app.ingestion.document import Block, ParsedDocument, Section
from app.ingestion.parse_grobid import parse_tei, parse_with_grobid
from app.ingestion.parse_pymupdf import is_scanned, parse_with_pymupdf
from app.ingestion.pipeline import PipelineError, parse_pdf
from app.settings import get_settings
from tests.pdfs import make_paper_pdf, make_scanned_pdf

FIX = Path(__file__).parent / "fixtures"


def test_pymupdf_parser_sections_pages_references():
    parsed = parse_with_pymupdf(make_paper_pdf())
    headings = [s.heading for s in parsed.sections]
    assert parsed.title == "Rainfall Variability and Maize Yields in Nakuru County"
    assert "Abstract" in headings
    assert ["1. Introduction", "2. Methods", "3. Results"] == [h for h in headings if h[0].isdigit()]
    assert parsed.abstract.startswith("We study how rainfall")
    methods = next(s for s in parsed.sections if s.heading == "2. Methods")
    assert methods.pages == (3, 3)
    # running header and page numbers removed
    all_text = " ".join(b.text for s in parsed.sections for b in s.blocks)
    assert "Journal of Test Agronomy" not in all_text
    assert len(parsed.references) == 2
    assert parsed.references[0].doi == "10.1234/maize.2020.1"
    assert parsed.page_count == 5 and parsed.parser == "pymupdf"


def test_scanned_detection():
    with pymupdf.open(stream=make_scanned_pdf(), filetype="pdf") as pdf:
        assert is_scanned(pdf)
    with pymupdf.open(stream=make_paper_pdf(), filetype="pdf") as pdf:
        assert not is_scanned(pdf)


async def test_scanned_pdf_fails_clearly_when_ocr_disabled(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "ocr_enabled", False)
    with pytest.raises(PipelineError, match="scanned image with no text layer, and OCR is disabled"):
        await parse_pdf(make_scanned_pdf(), s)


async def test_scanned_pdf_over_ocr_page_cap(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "ocr_enabled", True)
    monkeypatch.setattr(s, "ocr_max_pages", 2)
    with pytest.raises(PipelineError, match="OCR is limited to 2"):
        await parse_pdf(make_scanned_pdf(), s)


async def test_page_limit(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "max_pages", 3)
    with pytest.raises(PipelineError, match="limit is 3"):
        await parse_pdf(make_paper_pdf(), s)


def test_grobid_tei_parsing_with_page_coordinates():
    parsed = parse_tei((FIX / "grobid" / "sample.tei.xml").read_bytes(), page_count=12)
    assert parsed.title == "Rainfall Variability and Maize Yields"
    assert parsed.abstract.startswith("We study rainfall")
    by_heading = {s.heading: s for s in parsed.sections}
    assert list(by_heading) == ["Abstract", "1 Introduction", "2 Methods"]
    # paragraph spanning pages 3->4 is split into per-page blocks
    methods = by_heading["2 Methods"]
    assert [b.page for b in methods.blocks] == [3, 4]
    assert methods.pages == (3, 4)
    assert len(parsed.references) == 2
    assert parsed.references[0].doi == "10.1234/maize.2020.1"
    assert parsed.references[1].raw_text.startswith("Otieno")


@respx.mock
async def test_grobid_client_retries_503_and_sends_coordinates(monkeypatch):
    monkeypatch.setattr("app.ingestion.parse_grobid.asyncio.sleep", _no_sleep)
    route = respx.post("http://grobid:8070/api/processFulltextDocument").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, content=(FIX / "grobid" / "sample.tei.xml").read_bytes())]
    )
    parsed = await parse_with_grobid(b"%PDF-1.4", 12, base_url="http://grobid:8070", timeout=5)
    assert parsed.parser == "grobid" and route.call_count == 2
    body = route.calls[1].request.content
    assert b'name="teiCoordinates"' in body and b'name="segmentSentences"' in body


@respx.mock
async def test_grobid_failure_falls_back_to_pymupdf(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "grobid_url", "http://grobid:8070")
    respx.post("http://grobid:8070/api/processFulltextDocument").mock(return_value=httpx.Response(500))
    parsed = await parse_pdf(make_paper_pdf(), s)
    assert parsed.parser == "pymupdf"


async def _no_sleep(*_):
    return None


def _doc(sections):
    return ParsedDocument("T", None, sections, [], 3, "test")


def test_chunks_respect_sections_size_and_overlap():
    sentence = "Rainfall strongly shapes maize yield outcomes for farmers in Kenya."  # 10 words -> 13 tokens
    sec_a = Section("Intro", [Block(" ".join([sentence] * 40), 1), Block(" ".join([sentence] * 40), 2)])
    sec_b = Section("Methods", [Block("Short methods section.", 3)])
    chunks = chunk_document(_doc([sec_a, sec_b]), target=100, max_tokens=130, overlap=30)

    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    intro = [c for c in chunks if c.section_heading == "Intro"]
    assert all(c.token_count <= 130 for c in chunks)
    assert len(intro) > 3
    # overlap: each intro chunk starts with the tail of the previous one
    assert intro[1].text.startswith(sentence)
    # page ranges tracked, and a chunk can span the page break
    assert intro[0].page_start == 1 and intro[-1].page_end == 2
    assert any(c.page_start == 1 and c.page_end == 2 for c in intro)
    # never crosses sections
    methods = [c for c in chunks if c.section_heading == "Methods"]
    assert len(methods) == 1 and methods[0].text == "Short methods section." and methods[0].page_start == 3


def test_overlong_sentence_is_split():
    words = " ".join(f"w{i}" for i in range(1000))
    chunks = chunk_document(_doc([Section("S", [Block(words, 1)])]), target=400, max_tokens=500, overlap=50)
    assert len(chunks) >= 3 and all(c.token_count <= 500 for c in chunks)


def test_realistic_chunk_sizes_on_generated_paper():
    parsed = parse_with_pymupdf(make_paper_pdf(repeat=30))
    s = get_settings()
    chunks = chunk_document(
        parsed, target=s.chunk_target_tokens, max_tokens=s.chunk_max_tokens, overlap=s.chunk_overlap_tokens
    )
    body = [c for c in chunks if c.section_heading != "Abstract"]
    assert all(c.token_count <= 500 for c in chunks)
    assert max(c.token_count for c in body) >= 300
    assert count_tokens("one two three") == 4
