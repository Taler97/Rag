from __future__ import annotations

import pytest

from tracerag.api.app import _safe_build_generator
from tracerag.core.config import Settings
from tracerag.providers.llm.echo import EchoGenerator


def test_missing_key_degrades_instead_of_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没配 key 时不能抛异常：容器起不来比 503 更难排查。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings = Settings(models={"llm": {"provider": "deepseek", "model": "deepseek-chat"}})

    generator, error = _safe_build_generator(settings)

    assert generator is None
    assert error is not None
    assert "DEEPSEEK_API_KEY" in error


def test_configured_provider_is_returned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings = Settings(models={"llm": {"provider": "echo", "model": "echo"}})

    generator, error = _safe_build_generator(settings)

    assert isinstance(generator, EchoGenerator)
    assert error is None
