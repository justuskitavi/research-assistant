"""Application settings. Everything is read from environment variables (see .env.example)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# East African Community member states (ISO 3166-1 alpha-2). Used to decide what counts
# as a "local" result. Configurable through LOCAL_COUNTRY_CODES.
DEFAULT_LOCAL_COUNTRIES = ["KE", "UG", "TZ", "RW", "BI", "SS", "CD", "SO"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- core ---
    environment: Literal["dev", "test", "prod"] = "dev"
    database_url: str = "postgresql+asyncpg://ra_app:ra_app@localhost:5432/research_assistant"
    redis_url: str = "redis://localhost:6379/0"
    storage_dir: Path = Path("./data/storage")

    # --- HTTP etiquette ---
    # Contact email is put in the User-Agent so repository admins can reach us.
    contact_email: str = "TODO-set-contact@example.org"
    http_user_agent_name: str = "ResearchPaperAssistant/0.1"
    http_timeout_seconds: float = 30.0
    http_max_retries: int = 4
    http_default_rate_limit_per_sec: float = 1.0
    robots_cache_ttl_seconds: int = 6 * 3600

    # --- harvesting ---
    repositories_config: Path = Path("config/repositories.yaml")
    institutions_config: Path = Path("config/institutions.yaml")
    harvest_schedule_hour_utc: int = 2  # daily incremental harvest time
    local_country_codes: Annotated[list[str], NoDecode] = Field(default_factory=lambda: list(DEFAULT_LOCAL_COUNTRIES))

    # --- external APIs (keys optional unless noted) ---
    openalex_api_key: str | None = None
    core_api_key: str | None = None
    # Off by default: CORE's terms ask services that duplicate CORE search/discovery to
    # contact them for a licence (see docs/EXTERNAL_APIS.md).
    core_enabled: bool = False
    openalex_base_url: str = "https://api.openalex.org"
    semantic_scholar_base_url: str = "https://api.semanticscholar.org/graph/v1"
    arxiv_base_url: str = "https://export.arxiv.org/api/query"  # http:// redirects here
    core_base_url: str = "https://api.core.ac.uk/v3"
    semantic_scholar_api_key: str | None = None
    live_sources: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["openalex", "semantic_scholar", "arxiv"]
    )
    live_search_timeout_seconds: float = 8.0
    live_search_per_source_limit: int = 25

    # --- search ---
    local_boost: float = 1.5
    search_candidate_pool: int = 200
    rrf_k: int = 60
    # Vector matches below this cosine similarity are dropped. Model-dependent: tune it
    # on real data (bge-small scores tend to be high, so start around 0.5).
    search_min_vector_similarity: float = 0.5

    # --- embeddings ---
    embedding_provider: Literal["sentence-transformers", "openai-compatible", "hash"] = "sentence-transformers"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384  # must match the model; baked into the vector columns
    embedding_batch_size: int = 32
    embedding_api_base_url: str | None = None  # e.g. https://api.example.com/v1
    embedding_api_key: str | None = None

    # --- ingestion ---
    max_upload_mb: int = 50
    max_pages: int = 600
    download_timeout_seconds: float = 60.0
    download_max_redirects: int = 5
    grobid_url: str | None = "http://grobid:8070"
    grobid_timeout_seconds: float = 180.0
    ocr_enabled: bool = True
    ocr_languages: str = "eng"
    ocr_max_pages: int = 300
    ocr_timeout_seconds: int = 1800
    chunk_target_tokens: int = 400
    chunk_max_tokens: int = 500
    chunk_overlap_tokens: int = 50
    # Allow downloads from private/loopback addresses. Only for tests / local dev.
    allow_private_network_downloads: bool = False

    # --- Q&A ---
    llm_provider: Literal["anthropic", "fake"] = "anthropic"
    anthropic_api_key: str | None = None
    llm_model: str = "claude-opus-5-5"
    llm_max_tokens: int = 16000
    # Claude Opus 5.5 always thinks; effort controls depth/cost (low|medium|high|xhigh|max).
    llm_effort: str = "medium"
    # Server-side refusal fallback (Anthropic beta). "default" lets the API pick the
    # fallback model; set LLM_FALLBACKS_ENABLED=false to turn it off.
    llm_fallbacks_enabled: bool = True
    reranker: Literal["cross-encoder", "lexical", "none"] = "lexical"
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    ask_candidate_k: int = 30
    ask_context_k: int = 6
    ask_min_similarity: float = 0.35

    @field_validator("local_country_codes", "live_sources", mode="before")
    @classmethod
    def _split_csv(cls, v):
        if isinstance(v, str):
            return [x.strip() for x in v.split(",") if x.strip()]
        return v

    @property
    def user_agent(self) -> str:
        return f"{self.http_user_agent_name} (+mailto:{self.contact_email})"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def sync_database_url(self) -> str:
        """psycopg URL, used by Alembic."""
        return self.database_url.replace("+asyncpg", "+psycopg")


@lru_cache
def get_settings() -> Settings:
    return Settings()
