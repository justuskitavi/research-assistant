from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_embedder, get_live_connectors
from app.api.schemas import SearchRequest, SearchResponse
from app.auth import current_user
from app.db.models import User
from app.db.session import get_session
from app.providers.embeddings import EmbeddingProvider
from app.search.service import search
from app.settings import get_settings
from app.sources.base import SourceConnector

router = APIRouter(tags=["discovery"])


@router.post("/search", response_model=SearchResponse)
async def search_papers(
    req: SearchRequest,
    _user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    embedder: EmbeddingProvider = Depends(get_embedder),
    live_connectors: list[SourceConnector] = Depends(get_live_connectors),
) -> SearchResponse:
    """Search the local catalog (hybrid) plus live international sources.

    Results come back in two independently paginated groups, `local` (Kenya/East Africa)
    and `international`. A failing live source is listed in `sources_failed` and the
    rest of the search still returns.
    """
    return await search(session, req, settings=get_settings(), embedder=embedder, live_connectors=live_connectors)
