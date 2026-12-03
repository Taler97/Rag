"""Rerank provider 工厂。"""

from __future__ import annotations

from tracerag.core.config import Settings
from tracerag.providers.rerank.bailian import BailianReranker
from tracerag.providers.rerank.base import Reranker
from tracerag.providers.rerank.http_local import LocalHttpReranker


def build_reranker(settings: Settings) -> Reranker | None:
    cfg = settings.models.rerank
    if cfg.provider in {"none", "off"}:
        return None
    if cfg.provider == "local":
        return LocalHttpReranker(cfg.base_url, model=cfg.model)
    if cfg.provider == "bailian":
        if cfg.model == "bge-reranker-v2-m3":
            raise ValueError(
                "rerank.provider=bailian 时请把 rerank.model 设为 qwen3-rerank；"
                "bge-reranker-v2-m3 是本地服务模型名"
            )
        return BailianReranker(base_url=cfg.api_base_url, model=cfg.model)
    raise ValueError(f"暂不支持的 rerank provider: {cfg.provider}")


__all__ = ["Reranker", "build_reranker"]
