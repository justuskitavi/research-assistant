from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_embedder
from app.api.schemas import AskRequest, AskResponse
from app.auth import current_user
from app.db.models import User
from app.db.session import get_session
from app.providers.embeddings import EmbeddingProvider
from app.providers.llm import LLMError, LLMProvider, get_llm_provider
from app.qa.answer import answer_question
from app.qa.rerank import Reranker, get_reranker
from app.settings import get_settings

router = APIRouter(tags=["qa"])


@router.post("/ask", response_model=AskResponse)
async def ask(
    req: AskRequest,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    embedder: EmbeddingProvider = Depends(get_embedder),
    reranker: Reranker = Depends(get_reranker),
    llm: LLMProvider = Depends(get_llm_provider),
) -> AskResponse:
    """Answer from the caller's own ready papers only, with citations."""
    try:
        return await answer_question(
            session,
            owner_id=user.id,
            question=req.question,
            paper_ids=req.paper_ids,
            embedder=embedder,
            reranker=reranker,
            llm=llm,
            settings=get_settings(),
        )
    except LLMError as exc:
        code = status.HTTP_503_SERVICE_UNAVAILABLE if exc.retryable else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(code, str(exc)) from exc
