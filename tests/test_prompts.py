"""系统提示词外置：加载、覆盖、校验与 config_version 指纹。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tracerag.answer.generate import generate_answer
from tracerag.core.config import Settings
from tracerag.prompts import PromptError, fingerprint, get_prompt, load_prompts


class _FakeGenerator:
    def __init__(self) -> None:
        self.messages: list[dict[str, str]] = []

    def complete(self, messages: list[dict[str, str]], **_: object) -> str:
        self.messages = messages
        return "ok"


def test_builtin_chinese_prompts_exist() -> None:
    prompts = load_prompts(language="zh")
    assert set(prompts) == {"answer", "gate", "judge", "gold"}
    assert all(prompts.values())
    assert "证据" in prompts["answer"]


def test_english_prompts_exist() -> None:
    prompts = load_prompts(language="en")
    assert all(prompts.values())
    assert "evidence" in prompts["answer"]


def test_override_directory_is_per_file(tmp_path: Path) -> None:
    (tmp_path / "gate.md").write_text("自定义判定器", encoding="utf-8")
    prompts = load_prompts(language="zh", directory=str(tmp_path))
    assert prompts["gate"] == "自定义判定器"
    assert "证据" in prompts["answer"]  # 未覆盖的仍用内置


def test_empty_override_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "judge.md").write_text("   \n", encoding="utf-8")
    with pytest.raises(PromptError, match="为空"):
        load_prompts(language="zh", directory=str(tmp_path))


def test_unknown_language_is_rejected() -> None:
    with pytest.raises(PromptError, match="未知提示词语言"):
        load_prompts(language="fr")


def test_get_prompt_follows_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from tracerag.core import config as config_module

    monkeypatch.setattr(
        config_module,
        "get_settings",
        lambda: Settings(prompts={"language": "en"}),
    )
    assert "evidence" in get_prompt("answer")


def test_generate_answer_uses_external_prompt() -> None:
    generator = _FakeGenerator()
    generate_answer(generator, "问题", "证据", partial=False)  # type: ignore[arg-type]
    assert generator.messages[0]["content"] == load_prompts()["answer"]


def test_config_version_tracks_prompt_content(tmp_path: Path) -> None:
    from tracerag import prompts as prompts_module

    (tmp_path / "answer.md").write_text("版本一", encoding="utf-8")
    settings = Settings(prompts={"language": "zh", "dir": str(tmp_path)})
    prompts_module._load.cache_clear()
    first = settings.config_version
    first_fp = fingerprint("zh", str(tmp_path))

    (tmp_path / "answer.md").write_text("版本二", encoding="utf-8")
    prompts_module._load.cache_clear()
    second = settings.config_version
    second_fp = fingerprint("zh", str(tmp_path))

    assert first != second
    assert first_fp != second_fp


def test_config_version_survives_missing_prompt_dir() -> None:
    settings = Settings(prompts={"language": "zh", "dir": "/definitely/not/here"})
    assert settings.config_version.startswith("c-")
