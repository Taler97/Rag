"""系统提示词：内置 zh/en 模板 + 部署方覆盖目录。

提示词从代码里搬出来后，改动不再需要改代码；但它会影响回答行为，所以
内容指纹会折进 ``Settings.config_version``，trace 才能区分"哪版提示词"。

覆盖规则：``prompts.dir`` 里同名的 ``<name>.md`` 优先，缺的用内置语言目录兜底。
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

#: 可外置的四条系统提示。
NAMES = ("answer", "gate", "judge", "gold")
#: 内置语言目录。
LANGUAGES = ("zh", "en")

_BUILTIN = Path(__file__).resolve().parent


class PromptError(RuntimeError):
    """提示词缺失、为空或语言不支持。"""


def _read(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PromptError(f"读取提示词失败 {path}：{exc}") from exc
    if not text:
        raise PromptError(f"提示词为空：{path}")
    return text


@lru_cache(maxsize=8)
def _load(language: str, directory: str) -> dict[str, str]:
    if language not in LANGUAGES:
        raise PromptError(f"未知提示词语言 {language!r}；可选 {LANGUAGES}")
    override = Path(directory) if directory else None
    prompts: dict[str, str] = {}
    for name in NAMES:
        custom = override / f"{name}.md" if override is not None else None
        if custom is not None and custom.is_file():
            path = custom
        else:
            path = _BUILTIN / language / f"{name}.md"
        prompts[name] = _read(path)
    return prompts


def load_prompts(*, language: str = "zh", directory: str = "") -> dict[str, str]:
    """返回 ``{name: text}``；结果按 (language, directory) 缓存。"""
    return dict(_load(language, directory))


def get_prompt(
    name: str,
    *,
    language: str | None = None,
    directory: str | None = None,
) -> str:
    """取一条提示词；默认读取当前 Settings 的 language/dir。"""
    if name not in NAMES:
        raise PromptError(f"未知提示词 {name!r}；可选 {NAMES}")
    from tracerag.core.config import get_settings

    settings = get_settings()
    prompts = _load(
        language if language is not None else settings.prompts.language,
        directory if directory is not None else settings.prompts.dir,
    )
    return prompts[name]


def fingerprint(language: str, directory: str = "") -> str:
    """提示词内容指纹，用于 ``config_version``。"""
    prompts = _load(language, directory)
    payload = "|".join(f"{name}:{prompts[name]}" for name in NAMES)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


__all__ = [
    "LANGUAGES",
    "NAMES",
    "PromptError",
    "fingerprint",
    "get_prompt",
    "load_prompts",
]
