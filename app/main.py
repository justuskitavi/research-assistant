"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import ask, health, papers, search
from app.db.session import dispose_engine
from app.sources.http import PoliteClient


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = PoliteClient()
    try:
        yield
    finally:
        await app.state.http.aclose()
        await dispose_engine()


def create_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO)
    app = FastAPI(
        title="Research-Paper Assistant API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(health.router)
    app.include_router(search.router)
    app.include_router(papers.router)
    app.include_router(ask.router)
    return app


app = create_app()
