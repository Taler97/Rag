"""OpenAI 兼容的 Chat Completions 客户端。

既覆盖云端 DeepSeek，也覆盖本地 vLLM / Ollama / llama.cpp 的 OpenAI 兼容端点。
本地端点通常不需要 API key；云端由 ``DeepSeekGenerator`` 负责注入密钥。
"""

from __future__ import annotations

import time

import httpx

_RETRYABLE = frozenset({429, 500, 502, 503, 504})


class OpenAICompatibleGenerator:
    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        api_key: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 1200,
        max_retries: int = 3,
        timeout: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.model_id = model
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._max_retries = max_retries
        self.last_usage: dict[str, int] = {}
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout
        )

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        self.last_usage = {}
        payload: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "temperature": self._temperature if temperature is None else temperature,
            "max_tokens": self._max_tokens if max_tokens is None else max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        last_error = ""
        for attempt in range(self._max_retries + 1):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 8.0))
            try:
                resp = self._client.post("/chat/completions", json=payload)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if resp.status_code == 200:
                data = resp.json()
                try:
                    content = str(data["choices"][0]["message"]["content"] or "")
                except (KeyError, IndexError, TypeError) as exc:
                    raise RuntimeError(f"生成返回格式异常: {resp.text[:200]}") from exc
                usage = data.get("usage") or {}
                if isinstance(usage, dict):
                    self.last_usage = {
                        str(key): int(value)
                        for key, value in usage.items()
                        if isinstance(value, (int, float))
                    }
                return content
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            if resp.status_code not in _RETRYABLE:
                raise RuntimeError(f"生成请求失败 {last_error}")
        raise RuntimeError(f"生成重试失败 {last_error}")


__all__ = ["OpenAICompatibleGenerator"]
