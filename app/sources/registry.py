"""Builds connectors from configuration. To add a source, register its class here."""

from __future__ import annotations

import logging
from pathlib import Path

import yaml

from app.settings import Settings, get_settings
from app.sources.arxiv import ArxivConnector
from app.sources.base import SourceConnector
from app.sources.core import CoreConnector
from app.sources.http import PoliteClient
from app.sources.oai_pmh import OaiPmhConnector, RepositoryConfig
from app.sources.openalex import OpenAlexConnector
from app.sources.semantic_scholar import SemanticScholarConnector

log = logging.getLogger(__name__)

LIVE_CONNECTORS: dict[str, type[SourceConnector]] = {
    "openalex": OpenAlexConnector,
    "semantic_scholar": SemanticScholarConnector,
    "arxiv": ArxivConnector,
}


def load_repositories(path: Path | str | None = None) -> list[RepositoryConfig]:
    path = Path(path or get_settings().repositories_config)
    data = yaml.safe_load(path.read_text()) or {}
    repos = [RepositoryConfig(**r) for r in data.get("repositories", [])]
    names = [r.name for r in repos]
    if len(names) != len(set(names)):
        raise ValueError(f"duplicate repository names in {path}")
    return repos


def build_live_connectors(client: PoliteClient, settings: Settings | None = None) -> list[SourceConnector]:
    settings = settings or get_settings()
    out = []
    for name in settings.live_sources:
        cls = LIVE_CONNECTORS.get(name)
        if cls is None:
            log.warning("unknown live source %r in LIVE_SOURCES; ignoring", name)
            continue
        out.append(cls(client))
    return out


def build_harvest_connectors(
    client: PoliteClient, settings: Settings | None = None, *, only: str | None = None
) -> list[SourceConnector]:
    """Enabled OAI-PMH repositories + OpenAlex (Kenya, if keyed) + CORE (if enabled)."""
    settings = settings or get_settings()
    out: list[SourceConnector] = []
    for repo in load_repositories(settings.repositories_config):
        if not repo.enabled:
            continue
        if not repo.base_url:
            log.warning("repository %s is enabled but has no base_url; skipping", repo.name)
            continue
        out.append(OaiPmhConnector(repo, client))
    if settings.openalex_api_key:
        out.append(OpenAlexConnector(client))
    if settings.core_enabled and settings.core_api_key:
        out.append(CoreConnector(client))
    if only:
        out = [c for c in out if c.name in (only, f"oai:{only}")]
    return out


def get_live_connector(client: PoliteClient, name: str) -> SourceConnector | None:
    cls = LIVE_CONNECTORS.get(name)
    return cls(client) if cls else None
