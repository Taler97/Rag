"""任意 OpenAI 兼容 ``/embeddings`` 的客户端。

覆盖 vLLM / Ollama / Azure / 自建网关等：请求只发 ``model`` / ``input`` /
``encoding_format``，不额外发 ``dimensions``——不少自建服务会因未知字段返回 400，
维度靠配置里的 ``dim`` 校验。

鉴权用 ``api_key_env`` 指定的环境变量名；留空表示不带 Authorization（本地服务常见）。
"""

from __future__ import annotations

import os
import time

import httpx

from tracerag.core.contracts import EmbeddingSpec

_RETRYABLE = frozenset({429, 500, 502, 503, 504})


class OpenAICompatibleEmbedder:
    def __init__(
        self,
        *,
        spec: EmbeddingSpec,
        base_url: str,
        api_key: str | None = None,
        api_key_env: str = "",
        batch_size: int = 32,
        max_retries: int = 3,
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = api_key or (os.environ.get(api_key_env) if api_key_env else None)
        self.spec = spec
        self._batch = max(1, batch_size)
        self._max_retries = max_retries
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout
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
        payload = {
            "model": self.spec.model_id,
            "input": texts,
            "encoding_format": "float",
        }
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


__all__ = ["OpenAICompatibleEmbedder"]
