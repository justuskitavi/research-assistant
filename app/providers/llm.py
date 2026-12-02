"""Pluggable LLM providers for grounded answering.

`AnthropicProvider` calls Claude through the official SDK. `FakeLLMProvider` is
deterministic and used in tests and offline development.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import lru_cache

from app.settings import Settings, get_settings

log = logging.getLogger(__name__)


class LLMError(Exception):
    """Provider failure. `retryable` is a hint for the HTTP layer (503 vs 502)."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class LLMResult:
    text: str
    model: str
    refused: bool = False


class LLMProvider(ABC):
    @abstractmethod
    async def complete(self, *, system: str, user: str) -> LLMResult: ...


class AnthropicProvider(LLMProvider):
    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, settings: Settings) -> None:
        import anthropic

        self._anthropic = anthropic
        # api_key=None lets the SDK resolve credentials from the environment.
        self.client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        self.model = settings.llm_model
        self.max_tokens = settings.llm_max_tokens
        self.effort = settings.llm_effort
        self.fallbacks = settings.llm_fallbacks_enabled

    async def complete(self, *, system: str, user: str) -> LLMResult:
        a = self._anthropic
        kwargs: dict = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort},
        )
        try:
            if self.fallbacks:
                response = await self.client.beta.messages.create(
                    betas=[self.FALLBACK_BETA], fallbacks="default", **kwargs
                )
            else:
                response = await self.client.messages.create(**kwargs)
        except a.RateLimitError as exc:
            raise LLMError("LLM rate limited", retryable=True) from exc
        except (a.AuthenticationError, a.PermissionDeniedError) as exc:
            raise LLMError("LLM credentials rejected; check ANTHROPIC_API_KEY") from exc
        except a.BadRequestError as exc:
            raise LLMError(f"LLM rejected the request: {exc.message}") from exc
        except a.APIStatusError as exc:
            raise LLMError(f"LLM error {exc.status_code}", retryable=exc.status_code >= 500) from exc
        except a.APIConnectionError as exc:
            raise LLMError("could not reach the LLM API", retryable=True) from exc

        if response.stop_reason == "refusal":
            log.warning("LLM refused (request id %s)", getattr(response, "_request_id", None))
            return LLMResult(text="", model=response.model, refused=True)
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        if response.stop_reason == "max_tokens":
            log.warning("LLM answer truncated at max_tokens=%s", self.max_tokens)
        return LLMResult(text=text, model=response.model)


class FakeLLMProvider(LLMProvider):
    """Echoes the first context passage with a citation, so tests can assert on it."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def complete(self, *, system: str, user: str) -> LLMResult:
        self.calls.append({"system": system, "user": user})
        first = user.split("[1]", 1)[1].split("\n", 2)[1] if "[1]" in user else ""
        return LLMResult(text=f"According to the sources, {first[:200]} [1]", model="fake")


def build_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "fake":
        return FakeLLMProvider()
    return AnthropicProvider(settings)


@lru_cache
def get_llm_provider() -> LLMProvider:
    return build_llm_provider(get_settings())
