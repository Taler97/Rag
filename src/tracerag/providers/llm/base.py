"""生成模型端口。"""

from __future__ import annotations

from typing import Protocol


class Generator(Protocol):
    model_id: str

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        json_mode: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str: ...


__all__ = ["Generator"]
