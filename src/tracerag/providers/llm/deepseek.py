"""DeepSeek OpenAI 兼容客户端。"""

from __future__ import annotations

import os

import httpx

from tracerag.providers.llm.openai_compatible import OpenAICompatibleGenerator


class DeepSeekGenerator(OpenAICompatibleGenerator):
    def __init__(
        self,
        *,
        model: str = "deepseek-chat",
        base_url: str = "https://api.deepseek.com/v1",
        api_key: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 1200,
        max_retries: int = 3,
        timeout: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        if not key:
            raise RuntimeError("缺少 DEEPSEEK_API_KEY 环境变量")
        super().__init__(
            model=model,
            base_url=base_url,
            api_key=key,
            temperature=temperature,
            max_tokens=max_tokens,
            max_retries=max_retries,
            timeout=timeout,
            client=client,
        )


__all__ = ["DeepSeekGenerator"]
