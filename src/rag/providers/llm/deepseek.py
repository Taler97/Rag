"""DeepSeek OpenAI 兼容客户端。"""

from __future__ import annotations

import os
import time

import httpx

_RETRYABLE = frozenset({429, 500, 502, 503, 504})


class DeepSeekGenerator:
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
        self.model_id = model
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._max_retries = max_retries
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            timeout=timeout,
        )

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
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
                    return str(data["choices"][0]["message"]["content"] or "")
                except (KeyError, IndexError, TypeError) as exc:
                    raise RuntimeError(f"生成返回格式异常: {resp.text[:200]}") from exc
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
            if resp.status_code not in _RETRYABLE:
                raise RuntimeError(f"生成请求失败 {last_error}")
        raise RuntimeError(f"生成重试失败 {last_error}")


__all__ = ["DeepSeekGenerator"]
