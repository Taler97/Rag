"""Cohere 风格 rerank 客户端（任意 ``POST /rerank``）。

请求 ``{model, query, documents, top_n}``，响应 ``results: [{index, relevance_score}]``。
兼容两种打分字段：

- ``relevance_score``：Cohere / Jina / vLLM / SiliconFlow / Infinity；
- ``score``：TEI 与部分本地 bge 服务。

``base_url`` 要包含版本前缀（如 ``https://api.siliconflow.cn/v1``），
请求路径固定为 ``/rerank``。
"""

from __future__ import annotations

import os
import time

import httpx

_RETRYABLE = frozenset({429, 500, 502, 503, 504})
_DEFAULT_DOC_CHAR_LIMIT = 3000


class CohereReranker:
    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        api_key: str | None = None,
        api_key_env: str = "",
        doc_char_limit: int = _DEFAULT_DOC_CHAR_LIMIT,
        max_retries: int = 3,
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = api_key or (os.environ.get(api_key_env) if api_key_env else None)
        if not 1 <= doc_char_limit <= 4000:
            raise ValueError("doc_char_limit 必须在 1..4000 之间")
        self.model_id = model
        self._model = model
        self._doc_limit = doc_char_limit
        self._max_retries = max_retries
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout
        )

    def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[tuple[int, float]]:
        if not documents:
            return []
        payload: dict[str, object] = {
            "model": self._model,
            "query": query,
            "documents": [doc[: self._doc_limit] for doc in documents],
        }
        if top_n:
            payload["top_n"] = top_n

        last_error = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 8.0))
            try:
                resp = self._client.post("/rerank", json=payload)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if resp.status_code == 200:
                ranked = self._parse(resp.json(), len(documents))
                return ranked[:top_n] if top_n else ranked
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            if resp.status_code not in _RETRYABLE:
                raise RuntimeError(f"rerank 请求失败 {last_error}")
        raise RuntimeError(f"rerank 重试失败 {last_error}")

    @staticmethod
    def _parse(data: dict, expected: int) -> list[tuple[int, float]]:
        results = data.get("results")
        if not isinstance(results, list) or not results:
            raise ValueError(f"rerank 返回格式异常: {str(data)[:200]}")
        ranked: list[tuple[int, float]] = []
        for item in results:
            index = int(item["index"])
            if not 0 <= index < expected:
                raise ValueError(f"rerank 返回下标 {index} 越界（共 {expected} 条）")
            score = item.get("relevance_score", item.get("score"))
            if score is None:
                raise ValueError(f"rerank 结果缺少 relevance_score/score: {str(item)[:120]}")
            ranked.append((index, round(float(score), 6)))
        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked


__all__ = ["CohereReranker"]
