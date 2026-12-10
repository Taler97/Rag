"""Embedding provider 工厂。"""

from __future__ import annotations

from tracerag.core.config import Settings
from tracerag.core.contracts import EmbeddingSpec
from tracerag.providers.embedding.bailian import BailianEmbedder
from tracerag.providers.embedding.base import Embedder
from tracerag.providers.embedding.hash import HashEmbedder
from tracerag.providers.embedding.http_local import LocalHttpEmbedder
from tracerag.providers.embedding.openai_compatible import OpenAICompatibleEmbedder
from tracerag.providers.embedding.siliconflow import SiliconFlowEmbedder


def spec_from_settings(settings: Settings) -> EmbeddingSpec:
    cfg = settings.models.embedding
    return EmbeddingSpec(
        model_id=cfg.model,
        dim=cfg.dim,
        revision=cfg.revision,
        query_prefix=cfg.query_prefix,
        doc_prefix=cfg.doc_prefix,
    )


def build_embedder(settings: Settings) -> Embedder:
    cfg = settings.models.embedding
    spec = spec_from_settings(settings)
    if cfg.provider == "local":
        return LocalHttpEmbedder(cfg.base_url, spec=spec)
    if cfg.provider == "bailian":
        return BailianEmbedder(spec=spec, base_url=cfg.api_base_url)
    if cfg.provider == "siliconflow":
        return SiliconFlowEmbedder(spec=spec, base_url=cfg.api_base_url)
    if cfg.provider == "hash":
        return HashEmbedder(spec)
    if cfg.provider in {"openai_compatible", "generic"}:
        return OpenAICompatibleEmbedder(
            spec=spec,
            base_url=cfg.base_url,
            api_key_env=cfg.api_key_env,
        )
    raise ValueError(f"暂不支持的 embedding provider: {cfg.provider}")


__all__ = ["Embedder", "build_embedder", "spec_from_settings"]
