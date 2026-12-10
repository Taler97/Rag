"""SiliconFlow（硅基流动）embedding，OpenAI 兼容接口。"""

from __future__ import annotations

import os
import time

import httpx

from tracerag.core.contracts import EmbeddingSpec

_DEFAULT_BASE_URL = "https://api.siliconflow.cn/v1"
_MAX_BATCH = 10
_RETRYABLE = frozenset({429, 500, 502, 503, 504})


class SiliconFlowEmbedder:
    def __init__(
        self,
        *,
        spec: EmbeddingSpec,
        api_key: str | None = None,
        base_url: str | None = None,
        batch_size: int = _MAX_BATCH,
        max_retries: int = 4,
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = api_key or os.environ.get("SILICONFLOW_API_KEY")
        if not key:
            raise RuntimeError("缺少 SILICONFLOW_API_KEY 环境变量")
        if not 1 <= batch_size <= _MAX_BATCH:
            raise ValueError(f"batch_size 必须在 1..{_MAX_BATCH} 之间")
        self.spec = spec
        self._batch = batch_size
        self._max_retries = max_retries
        self._client = client or httpx.Client(
            base_url=base_url or _DEFAULT_BASE_URL,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed([self.spec.doc_prefix + text for text in texts])

    def embed_query(self, text: str) -> list[float]:
        return self._embed([self.spec.query_prefix + text])[0]

    def _embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch):
            vectors.extend(self._request(texts[start : start + self._batch]))
        return vectors

    def _request(self, texts: list[str]) -> list[list[float]]:
        payload: dict[str, object] = {
            "model": self.spec.model_id,
            "input": texts,
            "encoding_format": "float",
        }
        # Qwen3-Embedding 支持 MRL 截断：4B/8B 原生 2560/4096 维，
        # 传 dimensions 可以落到配置维度（pgvector HNSW 上限 2000）。
        if self.spec.model_id.startswith("Qwen/Qwen3-Embedding"):
            payload["dimensions"] = self.spec.dim
        last_error = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 8.0))
            try:
                resp = self._client.post("/embeddings", json=payload)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if resp.status_code == 200:
                items = sorted(resp.json()["data"], key=lambda item: item["index"])
                vectors = [item["embedding"] for item in items]
                if len(vectors) != len(texts):
                    raise ValueError(f"返回 {len(vectors)} 条向量，期望 {len(texts)} 条")
                for vec in vectors:
                    if len(vec) != self.spec.dim:
                        raise ValueError(
                            f"返回维度 {len(vec)} 与配置 dim={self.spec.dim} 不一致"
                        )
                return vectors
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            if resp.status_code not in _RETRYABLE:
                raise RuntimeError(f"embedding 请求失败 {last_error}")
        raise RuntimeError(f"embedding 重试失败 {last_error}")


__all__ = ["SiliconFlowEmbedder"]
