"""Rerank 端口。"""

from __future__ import annotations

from typing import Protocol


class Reranker(Protocol):
    model_id: str

    def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[tuple[int, float]]: ...


__all__ = ["Reranker"]
