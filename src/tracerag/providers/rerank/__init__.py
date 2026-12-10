"""Rerank provider 工厂。"""

from __future__ import annotations

from tracerag.core.config import RerankStageConfig, Settings
from tracerag.providers.rerank.bailian import BailianReranker
from tracerag.providers.rerank.base import Reranker
from tracerag.providers.rerank.cascade import CascadeReranker
from tracerag.providers.rerank.cohere import CohereReranker
from tracerag.providers.rerank.http_local import LocalHttpReranker
from tracerag.providers.rerank.siliconflow import SiliconFlowReranker


def _build_one(
    *,
    provider: str,
    base_url: str,
    api_base_url: str,
    model: str,
    api_key_env: str = "",
) -> Reranker | None:
    if provider in {"none", "off"}:
        return None
    if provider == "local":
        return LocalHttpReranker(base_url, model=model)
    if provider == "bailian":
        if model == "bge-reranker-v2-m3":
            raise ValueError(
                "rerank.provider=bailian 时请把 rerank.model 设为 qwen3-rerank；"
                "bge-reranker-v2-m3 是本地服务模型名"
            )
        return BailianReranker(base_url=api_base_url, model=model)
    if provider == "siliconflow":
        return SiliconFlowReranker(base_url=api_base_url, model=model)
    if provider in {"cohere", "openai_compatible"}:
        return CohereReranker(base_url=base_url, model=model, api_key_env=api_key_env)
    raise ValueError(f"暂不支持的 rerank provider: {provider}")


def build_reranker(settings: Settings) -> Reranker | None:
    cfg = settings.models.rerank
    if cfg.provider == "cascade":
        if cfg.coarse is None or cfg.fine is None:
            raise ValueError("rerank.provider=cascade 必须同时配置 coarse 和 fine")
        coarse = _build_stage(cfg.coarse)
        fine = _build_stage(cfg.fine)
        if coarse is None or fine is None:
            raise ValueError("cascade 的粗排/精排不能是 none")
        return CascadeReranker(coarse, fine, coarse_keep=cfg.coarse_keep)
    return _build_one(
        provider=cfg.provider,
        base_url=cfg.base_url,
        api_base_url=cfg.api_base_url,
        model=cfg.model,
        api_key_env=cfg.api_key_env,
    )


def _build_stage(cfg: RerankStageConfig) -> Reranker | None:
    return _build_one(
        provider=cfg.provider,
        base_url=cfg.base_url,
        api_base_url=cfg.api_base_url,
        model=cfg.model,
        api_key_env=cfg.api_key_env,
    )


__all__ = ["Reranker", "build_reranker"]
