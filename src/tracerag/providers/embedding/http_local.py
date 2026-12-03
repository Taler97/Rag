"""本地模型服务（Qwen3-Embedding）的 HTTP 客户端。

查询侧必须带指令前缀，文档侧不带；前缀写进 EmbeddingSpec 的 fingerprint。
"""

from __future__ import annotations

import time

import httpx

from tracerag.core.contracts import EmbeddingSpec

_RETRYABLE = frozenset({429, 500, 502, 503, 504})


class LocalHttpEmbedder:
    def __init__(
        self,
        base_url: str,
        *,
        spec: EmbeddingSpec,
        batch_size: int = 64,
        max_retries: int = 2,
        timeout: float = 300.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.spec = spec
        self._batch = max(1, batch_size)
        self._max_retries = max_retries
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embed([self.spec.doc_prefix + text for text in texts])

    def embed_query(self, text: str) -> list[float]:
        vectors = self._embed([self.spec.query_prefix + text])
        return vectors[0]

    def _embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch):
            vectors.extend(self._request(texts[start : start + self._batch]))
        return vectors

    def _request(self, texts: list[str]) -> list[list[float]]:
        last_error = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 4.0))
            try:
                resp = self._client.post("/embed", json={"texts": texts})
            except httpx.ConnectError as exc:
                raise RuntimeError(
                    "本地模型服务不可达；请先启动 services/model-svc（默认 127.0.0.1:8770）"
                ) from exc
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if resp.status_code == 200:
                return self._parse(resp.json(), len(texts))
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            if resp.status_code not in _RETRYABLE:
                raise RuntimeError(f"本地 embedding 请求失败 {last_error}")
        raise RuntimeError(f"本地 embedding 重试失败 {last_error}")

    def _parse(self, data: dict, expected: int) -> list[list[float]]:
        vectors = data.get("vectors")
        if not isinstance(vectors, list) or len(vectors) != expected:
            got = len(vectors) if isinstance(vectors, list) else "非列表"
            raise ValueError(f"本地服务返回 {got} 条向量，期望 {expected} 条")
        for vec in vectors:
            if len(vec) != self.spec.dim:
                raise ValueError(f"返回维度 {len(vec)} 与配置 dim={self.spec.dim} 不一致")
        return vectors


__all__ = ["LocalHttpEmbedder"]
