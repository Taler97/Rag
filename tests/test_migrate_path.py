from __future__ import annotations

from pathlib import Path

from tracerag.store.migrate import resolve_migrations_dir


def test_env_override_wins(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "custom-migrations"
    target.mkdir()
    monkeypatch.setenv("TRACERAG_MIGRATIONS_DIR", str(target))

    assert resolve_migrations_dir() == target


def test_cwd_is_used_before_the_source_tree(tmp_path: Path, monkeypatch) -> None:
    """容器里的情形：包装在 site-packages，migrations 在 WORKDIR 旁边。"""
    (tmp_path / "migrations").mkdir()
    monkeypatch.delenv("TRACERAG_MIGRATIONS_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    assert resolve_migrations_dir() == tmp_path / "migrations"


def test_source_tree_fallback(monkeypatch) -> None:
    """源码树里跑：cwd 可能不在仓库根，但仍应找到仓库的 migrations/。"""
    monkeypatch.delenv("TRACERAG_MIGRATIONS_DIR", raising=False)
    monkeypatch.chdir(Path.cwd().anchor)  # 例如 C:\ 或 /

    resolved = resolve_migrations_dir()

    assert resolved.name == "migrations"
