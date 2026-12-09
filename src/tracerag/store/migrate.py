"""SQL 迁移 runner。

只做三件事：按文件名顺序执行 migrations/*.sql、记录版本、重复执行时跳过。
不做 ORM，也不解析 SQL；复杂逻辑留在 SQL 文件里。
"""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
from psycopg import ClientCursor
from psycopg.rows import dict_row

from tracerag.store.db import connect


def resolve_migrations_dir() -> Path:
    """定位 ``migrations/`` 目录。

    不能只在导入时用 ``__file__`` 推算：装成 wheel 之后
    ``__file__`` 在 site-packages 里，推算出来的是
    ``/usr/local/lib/python3.12/migrations``——容器里就是这么炸的。

    顺序：显式环境变量 → 当前工作目录 → 源码树的仓库根。
    """
    configured = os.environ.get("TRACERAG_MIGRATIONS_DIR")
    if configured:
        return Path(configured)

    cwd_candidate = Path.cwd() / "migrations"
    if cwd_candidate.is_dir():
        return cwd_candidate

    source_candidate = Path(__file__).resolve().parents[3] / "migrations"
    if source_candidate.is_dir():
        return source_candidate

    # 都不存在时返回工作目录候选，让报错信息指向用户实际能修的位置。
    return cwd_candidate


def _resolve_dir(migrations_dir: Path | None) -> Path:
    return migrations_dir if migrations_dir is not None else resolve_migrations_dir()

_BOOTSTRAP = """
CREATE SCHEMA IF NOT EXISTS rag;
CREATE TABLE IF NOT EXISTS rag.schema_migrations (
    version    text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);
"""


def _migration_files(migrations_dir: Path) -> list[Path]:
    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"迁移目录不存在: {migrations_dir}")
    return sorted(p for p in migrations_dir.glob("*.sql") if p.is_file())


def applied_versions(dsn: str) -> set[str]:
    with connect(dsn) as conn:
        conn.execute(_BOOTSTRAP)
        conn.commit()
        rows = conn.execute("SELECT version FROM rag.schema_migrations").fetchall()
    return {row["version"] for row in rows}


def migrate(
    dsn: str,
    *,
    migrations_dir: Path | None = None,
    dry_run: bool = False,
) -> list[str]:
    """执行未应用的迁移，返回本次应用的版本列表。"""
    root = _resolve_dir(migrations_dir)
    files = _migration_files(root)

    with psycopg.connect(
        dsn,
        row_factory=dict_row,
        cursor_factory=ClientCursor,
        autocommit=False,
        connect_timeout=10,
    ) as conn:
        conn.execute(_BOOTSTRAP)
        conn.commit()
        done = {
            row["version"]
            for row in conn.execute("SELECT version FROM rag.schema_migrations").fetchall()
        }

        applied: list[str] = []
        for path in files:
            version = path.stem
            if version in done:
                continue
            if dry_run:
                applied.append(version)
                continue

            sql = path.read_text(encoding="utf-8")
            with conn.transaction():
                # ClientCursor 走简单查询协议，允许一个文件里有多条语句和 DO 块。
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO rag.schema_migrations (version) VALUES (%s)",
                    (version,),
                )
            applied.append(version)
    return applied


__all__ = ["applied_versions", "migrate", "resolve_migrations_dir"]
