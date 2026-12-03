"""百炼（DashScope）原生 rerank 接口，仅用于云端基线校准。

本地部署是默认形态；这个适配器存在的目的，是在换本地模型前后用同一个
``qwen3-rerank`` 基线回答“差距是模型还是链路造成的”。它不参与默认配置，
也不会被 Query 服务自动选中。
"""

from __future__ import annotations

import os
import time

import httpx

_DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com"
_PATH = "/api/v1/services/rerank/text-rerank/text-rerank"
_MAX_DOCS = 500
_RETRYABLE = frozenset({429, 500, 502, 503, 504})
# 接口单条 document 上限 4000 token，超限直接 400；这里保守截断规避。
_DOC_CHAR_LIMIT = 3000


class BailianReranker:
    def __init__(
        self,
        *,
        model: str = "qwen3-rerank",
        api_key: str | None = None,
        base_url: str | None = None,
        doc_char_limit: int = _DOC_CHAR_LIMIT,
        max_retries: int = 4,
        timeout: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = api_key or os.environ.get("DASHSCOPE_API_KEY")
        if not key:
            raise RuntimeError("缺少 DASHSCOPE_API_KEY 环境变量")
        if not 1 <= doc_char_limit <= 4000:
            raise ValueError("doc_char_limit 必须在 1..4000 之间")
        self.model_id = model
        self._model = model
        self._doc_limit = doc_char_limit
        self._max_retries = max_retries
        self._client = client or httpx.Client(
            base_url=base_url or os.environ.get("DASHSCOPE_BASE_URL_NATIVE") or _DEFAULT_BASE_URL,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            timeout=timeout,
        )

    def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[tuple[int, float]]:
        if not documents:
            return []
        if len(documents) > _MAX_DOCS:
            raise ValueError(f"文档数 {len(documents)} 超过接口上限 {_MAX_DOCS}")

        parameters: dict[str, object] = {"return_documents": False}
        if top_n:
            parameters["top_n"] = top_n
        payload: dict[str, object] = {
            "model": self._model,
            "input": {
                "query": query,
                "documents": [doc[: self._doc_limit] for doc in documents],
            },
            "parameters": parameters,
        }

        last_error = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 8.0))
            try:
                resp = self._client.post(_PATH, json=payload)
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
        results = data.get("output", {}).get("results")
        if not isinstance(results, list) or not results:
            raise ValueError(f"rerank 返回格式异常: {str(data)[:200]}")
        ranked: list[tuple[int, float]] = []
        for item in results:
            index = int(item["index"])
            if not 0 <= index < expected:
                raise ValueError(f"rerank 返回下标 {index} 越界（共 {expected} 条）")
            ranked.append((index, round(float(item["relevance_score"]), 6)))
        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked


__all__ = ["BailianReranker"]
