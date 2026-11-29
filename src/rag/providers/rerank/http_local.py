"""本地 bge-reranker-v2-m3 的 HTTP 客户端。"""

from __future__ import annotations

import time

import httpx

_RETRYABLE = frozenset({429, 500, 502, 503, 504})


class LocalHttpReranker:
    def __init__(
        self,
        base_url: str,
        *,
        model: str = "bge-reranker-v2-m3",
        max_retries: int = 2,
        timeout: float = 300.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.model_id = model
        self._max_retries = max_retries
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[tuple[int, float]]:
        if not documents:
            return []
        payload: dict[str, object] = {"query": query, "documents": documents}
        if top_n:
            payload["top_n"] = top_n

        last_error = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 4.0))
            try:
                resp = self._client.post("/rerank", json=payload)
            except httpx.ConnectError as exc:
                raise RuntimeError(
                    "本地模型服务不可达；请先启动 services/model-svc（默认 127.0.0.1:8770）"
                ) from exc
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if resp.status_code == 200:
                ranked = self._parse(resp.json(), len(documents))
                return ranked[:top_n] if top_n else ranked
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            if resp.status_code not in _RETRYABLE:
                raise RuntimeError(f"本地 rerank 请求失败 {last_error}")
        raise RuntimeError(f"本地 rerank 重试失败 {last_error}")

    @staticmethod
    def _parse(data: dict, expected: int) -> list[tuple[int, float]]:
        results = data.get("results")
        if not isinstance(results, list) or not results:
            raise ValueError(f"本地 rerank 返回格式异常: {str(data)[:200]}")
        ranked: list[tuple[int, float]] = []
        for item in results:
            index = int(item["index"])
            if not 0 <= index < expected:
                raise ValueError(f"rerank 返回下标 {index} 越界（共 {expected} 条）")
            ranked.append((index, round(float(item["score"]), 6)))
        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked


__all__ = ["LocalHttpReranker"]
