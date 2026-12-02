"""Parser-independent representation of a parsed paper."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Block:
    text: str
    page: int | None  # 1-based


@dataclass
class Section:
    heading: str
    blocks: list[Block] = field(default_factory=list)

    @property
    def pages(self) -> tuple[int | None, int | None]:
        pages = [b.page for b in self.blocks if b.page is not None]
        return (min(pages), max(pages)) if pages else (None, None)


@dataclass
class Reference:
    raw_text: str
    doi: str | None = None


@dataclass
class ParsedDocument:
    title: str | None
    abstract: str | None
    sections: list[Section]
    references: list[Reference]
    page_count: int
    parser: str
    ocr_applied: bool = False

    @property
    def text_chars(self) -> int:
        return sum(len(b.text) for s in self.sections for b in s.blocks)
