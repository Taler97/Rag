"""LLM provider 工厂。"""

from __future__ import annotations

import os

from tracerag.core.config import Settings
from tracerag.providers.llm.base import Generator
from tracerag.providers.llm.deepseek import DeepSeekGenerator
from tracerag.providers.llm.echo import EchoGenerator
from tracerag.providers.llm.openai_compatible import OpenAICompatibleGenerator


def build_generator(settings: Settings) -> Generator:
    cfg = settings.models.llm
    if cfg.provider == "echo":
        return EchoGenerator(model_id=cfg.model or "echo")
    if cfg.provider == "dashscope":
        return OpenAICompatibleGenerator(
            model=cfg.model,
            base_url=cfg.base_url,
            api_key=os.environ.get("DASHSCOPE_API_KEY"),
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
        )
    if cfg.provider == "siliconflow":
        return OpenAICompatibleGenerator(
            model=cfg.model,
            base_url=cfg.base_url,
            api_key=os.environ.get("SILICONFLOW_API_KEY"),
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
        )
    if cfg.provider == "deepseek":
        return DeepSeekGenerator(
            model=cfg.model,
            base_url=cfg.base_url,
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
        )
    if cfg.provider in {"local", "openai_compatible"}:
        key = os.environ.get(cfg.api_key_env) if cfg.api_key_env else None
        return OpenAICompatibleGenerator(
            model=cfg.model,
            base_url=cfg.base_url,
            api_key=key,
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
        )
    raise ValueError(f"暂不支持的 LLM provider: {cfg.provider}")


__all__ = ["Generator", "build_generator"]
