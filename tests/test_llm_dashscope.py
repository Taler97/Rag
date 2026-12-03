from __future__ import annotations

from tracerag.core.config import Settings
from tracerag.providers.llm import build_generator


def test_build_dashscope_generator(monkeypatch) -> None:
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")
    settings = Settings(
        models={
            "llm": {
                "provider": "dashscope",
                "model": "qwen-plus",
                "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            }
        }
    )
    generator = build_generator(settings)
    assert generator.model_id == "qwen-plus"
