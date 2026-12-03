from __future__ import annotations

import json

import httpx
import pytest

from tracerag.core.config import Settings
from tracerag.providers.rerank import build_reranker
from tracerag.providers.rerank.bailian import BailianReranker


def _client(handler) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(handler), base_url="https://dashscope.aliyuncs.com"
    )


def test_bailian_rerank_parses_and_sorts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/services/rerank/text-rerank/text-rerank"
        payload = json.loads(request.content)
        assert payload["model"] == "qwen3-rerank"
        assert payload["input"]["documents"] == ["d1", "d2"]
        return httpx.Response(
            200,
            json={
                "output": {
                    "results": [
                        {"index": 1, "relevance_score": 0.8},
                        {"index": 0, "relevance_score": 0.2},
                    ]
                }
            },
        )

    reranker = BailianReranker(api_key="k", client=_client(handler))
    assert reranker.rerank("q", ["d1", "d2"]) == [(1, 0.8), (0, 0.2)]


def test_bailian_rerank_rejects_out_of_range_index() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"output": {"results": [{"index": 9, "relevance_score": 0.9}]}},
        )

    reranker = BailianReranker(api_key="k", client=_client(handler))
    with pytest.raises(ValueError, match="越界"):
        reranker.rerank("q", ["d1"])


def test_factory_requires_cloud_model_name(monkeypatch) -> None:
    monkeypatch.setenv("DASHSCOPE_API_KEY", "k")
    settings = Settings(models={"rerank": {"provider": "bailian", "model": "qwen3-rerank"}})
    assert isinstance(build_reranker(settings), BailianReranker)

    wrong = Settings(models={"rerank": {"provider": "bailian"}})
    with pytest.raises(ValueError, match="qwen3-rerank"):
        build_reranker(wrong)
