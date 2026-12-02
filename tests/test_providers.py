from types import SimpleNamespace

import httpx
import pytest

from app.ingestion.parse_pymupdf import split_references
from app.providers.embeddings import HashEmbeddingProvider, OpenAICompatibleProvider
from app.providers.llm import AnthropicProvider, LLMError
from app.settings import Settings


def _settings(**kw):
    return Settings(llm_provider="anthropic", anthropic_api_key="test-key", **kw)


class FakeMessages:
    def __init__(self, response=None, exc=None):
        self.response, self.exc, self.kwargs = response, exc, None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        return self.response


def _response(text="Answer [1]", stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason, model="claude-opus-5-5",
    )


async def test_anthropic_provider_request_shape_with_fallbacks():
    p = AnthropicProvider(_settings())
    fake = FakeMessages(_response())
    p.client = SimpleNamespace(beta=SimpleNamespace(messages=fake), messages=None)
    out = await p.complete(system="sys", user="question")
    assert out.text == "Answer [1]" and not out.refused
    k = fake.kwargs
    assert k["model"] == "claude-opus-5-5" and k["system"] == "sys"
    assert k["messages"] == [{"role": "user", "content": "question"}]
    assert k["output_config"] == {"effort": "medium"}
    assert k["betas"] == ["server-side-fallback-2026-07-01"] and k["fallbacks"] == "default"
    assert "thinking" not in k  # always-on on Opus 5.5; disabling would 400


async def test_anthropic_provider_without_fallbacks_and_refusal():
    p = AnthropicProvider(_settings(llm_fallbacks_enabled=False))
    fake = FakeMessages(_response(text="", stop_reason="refusal"))
    p.client = SimpleNamespace(messages=fake, beta=None)
    out = await p.complete(system="s", user="u")
    assert out.refused and "betas" not in fake.kwargs


async def test_anthropic_errors_are_mapped():
    import anthropic

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    p = AnthropicProvider(_settings())
    rate = anthropic.RateLimitError("slow down", response=httpx.Response(429, request=req), body=None)
    p.client = SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages(exc=rate)))
    with pytest.raises(LLMError) as e:
        await p.complete(system="s", user="u")
    assert e.value.retryable

    auth = anthropic.AuthenticationError("bad key", response=httpx.Response(401, request=req), body=None)
    p.client = SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages(exc=auth)))
    with pytest.raises(LLMError) as e:
        await p.complete(system="s", user="u")
    assert not e.value.retryable and "ANTHROPIC_API_KEY" in str(e.value)


async def test_openai_compatible_embeddings():
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = request.read()
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0.0, 1.0]},
                                                  {"index": 0, "embedding": [1.0, 0.0]}]})

    p = OpenAICompatibleProvider("https://emb.example/v1", "k", "m", 2, transport=httpx.MockTransport(handler))
    assert await p.embed_documents(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]  # re-ordered by index
    assert seen["auth"] == "Bearer k" and b'"model":"m"' in seen["body"].replace(b" ", b"")

    bad = OpenAICompatibleProvider("https://emb.example/v1", None, "m", 3, transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError, match="EMBEDDING_DIM=3"):
        await bad.embed_documents(["a", "b"])


async def test_hash_embeddings_are_normalised_and_similar_for_overlap():
    e = HashEmbeddingProvider(384)
    a, b, c = await e.embed_documents(["maize yields rainfall", "maize yield rainfall kenya", "quantum gauge"])
    dot = lambda x, y: sum(i * j for i, j in zip(x, y, strict=True))  # noqa: E731
    assert abs(dot(a, a) - 1) < 1e-9
    assert dot(a, b) > 0.6 > dot(a, c)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Kamau, J. (2020). Maize. J X. https://doi.org/10.1234/x Otieno, P. (2019). Seeds. Agronomy Y.", 2),
        ("[1] A. Smith, Title one. [2] B. Jones, Title two here.", 2),
        ("Mwangi, A. B., & Njoroge, C. (2018a). Long, title. Nairobi: UoN. Wekesa, D. (2017). Another one.", 2),
        ("Mwangi, A. B., Njoroge, C. and Otieno, P. (2018). Title here. Wekesa, D. (2017). Another one.", 2),
    ],
)
def test_split_references(text, expected):
    assert len(split_references(text)) == expected
