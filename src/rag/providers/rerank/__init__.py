"""Rerank provider 工厂。"""

from __future__ import annotations

from rag.core.config import Settings
from rag.providers.rerank.base import Reranker
from rag.providers.rerank.http_local import LocalHttpReranker


def build_reranker(settings: Settings) -> Reranker | None:
    cfg = settings.models.rerank
    if cfg.provider in {"none", "off"}:
        return None
    if cfg.provider == "local":
        return LocalHttpReranker(cfg.base_url, model=cfg.model)
    raise ValueError(f"暂不支持的 rerank provider: {cfg.provider}")


__all__ = ["Reranker", "build_reranker"]
