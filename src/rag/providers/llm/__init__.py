"""LLM provider 工厂。"""

from __future__ import annotations

from rag.core.config import Settings
from rag.providers.llm.base import Generator
from rag.providers.llm.deepseek import DeepSeekGenerator
from rag.providers.llm.openai_compatible import OpenAICompatibleGenerator


def build_generator(settings: Settings) -> Generator:
    cfg = settings.models.llm
    if cfg.provider == "deepseek":
        return DeepSeekGenerator(
            model=cfg.model,
            base_url=cfg.base_url,
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
        )
    if cfg.provider in {"local", "openai_compatible"}:
        return OpenAICompatibleGenerator(
            model=cfg.model,
            base_url=cfg.base_url,
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
        )
    raise ValueError(f"暂不支持的 LLM provider: {cfg.provider}")


__all__ = ["Generator", "build_generator"]
