from __future__ import annotations

import json

import httpx

from tracerag.core.config import Settings
from tracerag.core.contracts import EmbeddingSpec
from tracerag.providers.embedding import build_embedder
from tracerag.providers.embedding.siliconflow import SiliconFlowEmbedder
from tracerag.providers.llm import build_generator
from tracerag.providers.rerank import build_reranker
from tracerag.providers.rerank.siliconflow import SiliconFlowReranker


def _client(handler) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="https://api.siliconflow.cn/v1",
    )


def test_siliconflow_embeddings_parse_and_check_dim() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/embeddings"
        payload = json.loads(request.content)
        assert payload["model"] == "BAAI/bge-m3"
        assert payload["input"] == ["hello"]
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0.1, 0.2]}]})

    embedder = SiliconFlowEmbedder(
        spec=EmbeddingSpec(model_id="BAAI/bge-m3", dim=2),
        api_key="k",
        client=_client(handler),
    )
    assert embedder.embed_query("hello") == [0.1, 0.2]


def test_siliconflow_rerank_parses_and_sorts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/rerank"
        payload = json.loads(request.content)
        assert payload["model"] == "BAAI/bge-reranker-v2-m3"
        assert payload["documents"] == ["d1", "d2"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.8},
                    {"index": 0, "relevance_score": 0.2},
                ]
            },
        )

    reranker = SiliconFlowReranker(api_key="k", client=_client(handler))
    assert reranker.rerank("q", ["d1", "d2"]) == [(1, 0.8), (0, 0.2)]


def test_siliconflow_factories(monkeypatch) -> None:
    monkeypatch.setenv("SILICONFLOW_API_KEY", "k")
    settings = Settings(
        models={
            "embedding": {
                "provider": "siliconflow",
                "model": "BAAI/bge-m3",
                "dim": 1024,
                "api_base_url": "https://api.siliconflow.cn/v1",
            },
            "rerank": {
                "provider": "siliconflow",
                "model": "BAAI/bge-reranker-v2-m3",
                "api_base_url": "https://api.siliconflow.cn/v1",
            },
            "llm": {
                "provider": "siliconflow",
                "model": "Qwen/Qwen2.5-72B-Instruct",
                "base_url": "https://api.siliconflow.cn/v1",
            },
        }
    )
    assert isinstance(build_embedder(settings), SiliconFlowEmbedder)
    assert isinstance(build_reranker(settings), SiliconFlowReranker)
    assert build_generator(settings).model_id == "Qwen/Qwen2.5-72B-Instruct"
