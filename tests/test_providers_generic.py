"""通用 OpenAI 兼容 provider：任意 /v1/embeddings、Cohere 风格 rerank、带 key 的 chat。"""

from __future__ import annotations

import httpx
import pytest
import respx

from tracerag.core.config import Settings
from tracerag.core.contracts import EmbeddingSpec
from tracerag.providers.embedding import build_embedder
from tracerag.providers.embedding.openai_compatible import OpenAICompatibleEmbedder
from tracerag.providers.llm import build_generator
from tracerag.providers.rerank import build_reranker
from tracerag.providers.rerank.cohere import CohereReranker

GW = "http://gw.local/v1"


def _embedder(client: httpx.Client, dim: int = 4) -> OpenAICompatibleEmbedder:
    return OpenAICompatibleEmbedder(
        spec=EmbeddingSpec(model_id="m", dim=dim),
        base_url=GW,
        client=client,
    )


@respx.mock
def test_generic_embedder_payload_has_no_dimensions_field() -> None:
    route = respx.post(f"{GW}/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 4}]})
    )
    client = httpx.Client(base_url=GW, headers={"Authorization": "Bearer sk-gw"})

    vector = _embedder(client).embed_query("hi")

    assert vector == [0.1] * 4
    request = route.calls[0].request
    body = request.read().decode()
    assert '"model":"m"' in body
    assert "dimensions" not in body
    assert request.headers["authorization"] == "Bearer sk-gw"


@respx.mock
def test_generic_embedder_rejects_dim_mismatch() -> None:
    respx.post(f"{GW}/embeddings").mock(
        return_value=httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1] * 3}]})
    )
    with pytest.raises(ValueError, match="dim=4"):
        _embedder(httpx.Client(base_url=GW)).embed_query("hi")


@respx.mock
def test_cohere_rerank_reads_relevance_score() -> None:
    respx.post(f"{GW}/rerank").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {"index": 0, "relevance_score": 0.2},
                    {"index": 1, "relevance_score": 0.9},
                ]
            },
        )
    )
    ranked = CohereReranker(model="r", base_url=GW, client=httpx.Client(base_url=GW)).rerank(
        "q", ["a", "b"], top_n=1
    )
    assert ranked == [(1, 0.9)]


@respx.mock
def test_cohere_rerank_accepts_score_field() -> None:
    respx.post(f"{GW}/rerank").mock(
        return_value=httpx.Response(
            200, json={"results": [{"index": 0, "score": 0.4}, {"index": 1, "score": 0.7}]}
        )
    )
    ranked = CohereReranker(model="r", base_url=GW, client=httpx.Client(base_url=GW)).rerank(
        "q", ["a", "b"]
    )
    assert ranked == [(1, 0.7), (0, 0.4)]


def test_factories_wire_generic_providers() -> None:
    settings = Settings(
        models={
            "embedding": {
                "provider": "openai_compatible",
                "base_url": GW,
                "model": "m",
                "dim": 4,
            },
            "rerank": {"provider": "cohere", "base_url": GW, "model": "r"},
        }
    )
    assert isinstance(build_embedder(settings), OpenAICompatibleEmbedder)
    assert isinstance(build_reranker(settings), CohereReranker)


@respx.mock
def test_generic_llm_uses_configured_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_LLM_KEY", "sk-llm")
    route = respx.post(f"{GW}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )
    )
    settings = Settings(
        models={
            "llm": {
                "provider": "openai_compatible",
                "base_url": GW,
                "model": "m",
                "api_key_env": "MY_LLM_KEY",
            }
        }
    )
    generator = build_generator(settings)
    assert generator.complete([{"role": "user", "content": "hi"}]) == "ok"
    assert route.calls[0].request.headers["authorization"] == "Bearer sk-llm"
