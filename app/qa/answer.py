"""Retrieval-augmented answering over a user's own papers.

Flow: embed question -> owner-scoped vector search (optionally limited to paper_ids)
-> similarity threshold -> rerank -> prompt with numbered passages -> answer with [n]
citations mapped back to (paper, section, pages).

When nothing passes the threshold, the LLM is NOT called and the response says no
relevant content was found. Answers never fall back to general knowledge.

Summarize/compare features can reuse `retrieve()` and the provider interfaces here.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import AskResponse, Citation
from app.providers.embeddings import EmbeddingProvider
from app.providers.llm import LLMProvider
from app.qa.rerank import Reranker
from app.repositories.owner_scoped import ChunkHit, ChunksRepo
from app.settings import Settings

SYSTEM_PROMPT = """You answer questions about research papers using ONLY the numbered \
passages provided by the user. The passages come from papers in the user's private library.

Rules:
- Base every statement on the passages. Do not use outside knowledge, even if you know the answer.
- Cite the passages that support each sentence with bracketed numbers like [1] or [2][3].
- If the passages do not contain the answer, say that the papers provided do not answer \
the question, and briefly say what they do cover. Do not guess.
- Be concise and precise. Preserve numbers, units and qualifiers exactly as written."""

NO_CONTENT_ANSWER = (
    "I couldn't find anything relevant to this question in your ingested papers, so I "
    "can't answer it from your library. Try rephrasing, selecting different papers, or "
    "adding papers that cover this topic."
)
REFUSED_ANSWER = "The model declined to answer this question."

_CITE = re.compile(r"\[(\d{1,3})\]")


@dataclass
class Retrieved:
    hit: ChunkHit
    score: float


async def retrieve(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID,
    question: str,
    paper_ids: list[uuid.UUID] | None,
    embedder: EmbeddingProvider,
    reranker: Reranker,
    settings: Settings,
) -> list[Retrieved]:
    qvec = await embedder.embed_query(question)
    hits = await ChunksRepo(session, owner_id).search(qvec, k=settings.ask_candidate_k, document_ids=paper_ids)
    relevant = [h for h in hits if h.similarity >= settings.ask_min_similarity]
    if not relevant:
        return []
    ranked = await reranker.rerank(question, relevant)
    return [Retrieved(hit=h, score=s) for h, s in ranked[: settings.ask_context_k]]


def _pages(c) -> str:
    if c.page_start is None:
        return "page unknown"
    if c.page_end and c.page_end != c.page_start:
        return f"pp. {c.page_start}-{c.page_end}"
    return f"p. {c.page_start}"


def build_user_prompt(question: str, passages: list[Retrieved]) -> str:
    blocks = []
    for i, r in enumerate(passages, start=1):
        c = r.hit.chunk
        header = f'[{i}] "{r.hit.document_title or "Untitled"}", section: {c.section_heading or "n/a"}, {_pages(c)}'
        blocks.append(f"{header}\n{c.text}")
    return "Passages:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


async def answer_question(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID,
    question: str,
    paper_ids: list[uuid.UUID] | None,
    embedder: EmbeddingProvider,
    reranker: Reranker,
    llm: LLMProvider,
    settings: Settings,
) -> AskResponse:
    passages = await retrieve(
        session,
        owner_id=owner_id,
        question=question,
        paper_ids=paper_ids,
        embedder=embedder,
        reranker=reranker,
        settings=settings,
    )
    if not passages:
        return AskResponse(answer=NO_CONTENT_ANSWER, answered=False, citations=[])

    result = await llm.complete(system=SYSTEM_PROMPT, user=build_user_prompt(question, passages))
    if result.refused:
        return AskResponse(answer=REFUSED_ANSWER, answered=False, citations=[])

    cited = sorted({int(n) for n in _CITE.findall(result.text) if 1 <= int(n) <= len(passages)})
    # If the model cited nothing, still return what it was given so users can verify.
    indexes = cited or list(range(1, len(passages) + 1))
    citations = []
    for i in indexes:
        c = passages[i - 1].hit.chunk
        citations.append(
            Citation(
                index=i,
                document_id=c.document_id,
                title=passages[i - 1].hit.document_title,
                section=c.section_heading,
                page_start=c.page_start,
                page_end=c.page_end,
                chunk_id=c.id,
                snippet=c.text[:300],
            )
        )
    return AskResponse(answer=result.text, answered=True, citations=citations)
