"""Embedding 端口。"""

from __future__ import annotations

from typing import Protocol

from tracerag.core.contracts import EmbeddingSpec


class Embedder(Protocol):
    spec: EmbeddingSpec

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


__all__ = ["Embedder"]
