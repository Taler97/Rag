from __future__ import annotations

from pathlib import Path

from tracerag.store.migrate import resolve_migrations_dir


def test_env_override_wins(tmp_path: Path) -> None:
    target = tmp_path / "custom-migrations"
    target.mkdir()

    assert (
        resolve_migrations_dir(env_override=str(target), cwd=tmp_path) == target
    )


def test_cwd_is_used_before_package_copy(tmp_path: Path) -> None:
    """容器与源码树的情形：migrations 就在工作目录旁边。"""
    (tmp_path / "migrations").mkdir()
    package_root = tmp_path / "site-packages" / "tracerag"
    (package_root / "migrations").mkdir(parents=True)

    resolved = resolve_migrations_dir(cwd=tmp_path, package_root=package_root)

    assert resolved == tmp_path / "migrations"


def test_wheel_packaged_copy_is_used_when_cwd_has_none(tmp_path: Path) -> None:
    """pip 安装后的情形：工作目录没有 migrations，用 wheel 内置的那份。"""
    cwd = tmp_path / "somewhere"
    cwd.mkdir()
    package_root = tmp_path / "site-packages" / "tracerag"
    (package_root / "migrations").mkdir(parents=True)

    resolved = resolve_migrations_dir(cwd=cwd, package_root=package_root)

    assert resolved == package_root / "migrations"


def test_source_tree_fallback(tmp_path: Path) -> None:
    """cwd 与包内都没有时，回落到源码树仓库根。"""
    resolved = resolve_migrations_dir(cwd=tmp_path, package_root=tmp_path / "empty")

    assert resolved.name == "migrations"
    assert resolved.is_dir()
