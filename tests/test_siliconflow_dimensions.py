"""SiliconFlow embedding：Qwen3-Embedding 走 MRL 截断时要带 dimensions。"""

from __future__ import annotations

import json

import httpx
import respx

from tracerag.core.contracts import EmbeddingSpec
from tracerag.providers.embedding.siliconflow import SiliconFlowEmbedder

URL = "https://api.siliconflow.cn/v1/embeddings"


def _embedder(model: str) -> SiliconFlowEmbedder:
    return SiliconFlowEmbedder(
        spec=EmbeddingSpec(model_id=model, dim=1024, revision="v1"),
        api_key="test-key",
    )


@respx.mock
def test_qwen3_embedding_sends_dimensions() -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200, json={"data": [{"index": 0, "embedding": [0.0] * 1024}]}
        )
    )
    vector = _embedder("Qwen/Qwen3-Embedding-4B").embed_query("测试")
    assert len(vector) == 1024
    body = json.loads(route.calls[0].request.content)
    assert body["dimensions"] == 1024
    assert body["model"] == "Qwen/Qwen3-Embedding-4B"


@respx.mock
def test_non_qwen_model_omits_dimensions() -> None:
    route = respx.post(URL).mock(
        return_value=httpx.Response(
            200, json={"data": [{"index": 0, "embedding": [0.0] * 1024}]}
        )
    )
    _embedder("BAAI/bge-m3").embed_query("测试")
    body = json.loads(route.calls[0].request.content)
    assert "dimensions" not in body
