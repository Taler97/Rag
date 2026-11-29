from __future__ import annotations

from pathlib import Path

from rag.core.config import load_settings


def test_defaults_when_yaml_missing(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("RAG_CONFIG", str(tmp_path / "missing.yaml"))
    settings = load_settings()
    assert settings.retrieval.recall_k == 50
    assert settings.autopilot.control_ratio == 0.10


def test_yaml_override(monkeypatch, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("retrieval:\n  recall_k: 77\n", encoding="utf-8")
    monkeypatch.delenv("RAG_RETRIEVAL__RECALL_K", raising=False)
    settings = load_settings(config)
    assert settings.retrieval.recall_k == 77


def test_env_overrides_yaml(monkeypatch, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("retrieval:\n  recall_k: 77\n", encoding="utf-8")
    monkeypatch.setenv("RAG_RETRIEVAL__RECALL_K", "88")
    settings = load_settings(config)
    assert settings.retrieval.recall_k == 88
