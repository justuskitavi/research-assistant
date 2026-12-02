"""Section-aware chunking.

- Chunks never span sections.
- Each chunk is built from whole sentences up to about CHUNK_TARGET_TOKENS (hard cap
  CHUNK_MAX_TOKENS), with about CHUNK_OVERLAP_TOKENS of trailing sentences carried
  into the next chunk of the same section.
- Token counts are estimated (words * 1.3), which is close enough for sizing with
  subword tokenizers and model-independent.
- Each chunk keeps its section heading and page range.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from app.ingestion.document import ParsedDocument

_SENT = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]?[A-Z0-9])")
_WORD = re.compile(r"\S+")


def count_tokens(text: str) -> int:
    return math.ceil(len(_WORD.findall(text)) * 1.3)


@dataclass
class ChunkDraft:
    chunk_index: int
    section_heading: str
    page_start: int | None
    page_end: int | None
    text: str
    token_count: int


def _units(section):
    """(sentence, page) units; over-long sentences are split on word boundaries."""
    for block in section.blocks:
        for sent in _SENT.split(block.text):
            sent = sent.strip()
            if sent:
                yield sent, block.page


def chunk_document(doc: ParsedDocument, *, target: int, max_tokens: int, overlap: int) -> list[ChunkDraft]:
    drafts: list[ChunkDraft] = []

    def emit(units, heading):
        text = " ".join(u for u, _ in units)
        pages = [p for _, p in units if p is not None]
        drafts.append(
            ChunkDraft(
                len(drafts),
                heading,
                min(pages) if pages else None,
                max(pages) if pages else None,
                text,
                count_tokens(text),
            )
        )

    for section in doc.sections:
        units: list[tuple[str, int | None]] = []
        expanded: list[tuple[str, int | None]] = []
        for sent, page in _units(section):
            if count_tokens(sent) > max_tokens:
                words = sent.split()
                step = max(1, int(max_tokens / 1.3) - 5)
                expanded += [(" ".join(words[i : i + step]), page) for i in range(0, len(words), step)]
            else:
                expanded.append((sent, page))

        size = 0
        for sent, page in expanded:
            t = count_tokens(sent)
            if units and (size + t > max_tokens or size >= target):
                emit(units, section.heading)
                # carry trailing sentences as overlap
                carry, carried = [], 0
                for u in reversed(units):
                    ut = count_tokens(u[0])
                    if carried + ut > overlap:
                        break
                    carry.insert(0, u)
                    carried += ut
                units, size = carry, carried
            units.append((sent, page))
            size += t
        if units:
            # Avoid emitting a tail that is entirely overlap from the previous chunk.
            if (
                not drafts
                or drafts[-1].section_heading != section.heading
                or " ".join(u for u, _ in units) not in drafts[-1].text
            ):
                emit(units, section.heading)
    return drafts
