from __future__ import annotations

from pathlib import Path

from tracerag.core.config import Settings, load_settings


def test_defaults_when_yaml_missing(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TRACERAG_CONFIG", str(tmp_path / "missing.yaml"))
    settings = load_settings()
    assert settings.retrieval.recall_k == 50
    assert settings.autopilot.control_ratio == 0.10


def test_yaml_override(monkeypatch, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("retrieval:\n  recall_k: 77\n", encoding="utf-8")
    monkeypatch.delenv("TRACERAG_RETRIEVAL__RECALL_K", raising=False)
    settings = load_settings(config)
    assert settings.retrieval.recall_k == 77


def test_yaml_with_chinese_comment_uses_utf8(monkeypatch, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("# 中文注释\nretrieval:\n  recall_k: 66\n", encoding="utf-8")
    monkeypatch.delenv("TRACERAG_RETRIEVAL__RECALL_K", raising=False)
    settings = load_settings(config)
    assert settings.retrieval.recall_k == 66


def test_env_overrides_yaml(monkeypatch, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("retrieval:\n  recall_k: 77\n", encoding="utf-8")
    monkeypatch.setenv("TRACERAG_RETRIEVAL__RECALL_K", "88")
    settings = load_settings(config)
    assert settings.retrieval.recall_k == 88


def test_config_version_changes_with_effective_config() -> None:
    first = Settings()
    second = Settings(retrieval={"recall_k": 77})
    assert first.config_version.startswith("c-")
    assert first.config_version == Settings().config_version
    assert first.config_version != second.config_version
