"""SQL 迁移 runner。

职责只有四件：按文件名顺序执行 ``migrations/*.sql``、记录版本、重复执行时跳过、
以及在动手之前拦住两类事故：

1. **并发重放**：两个进程同时迁移时，后一个会看到"未应用"然后重复执行同一个文件。
   这里用 PostgreSQL 会话级 advisory lock 串行化，等不到锁就明确报错，不硬闯。
2. **历史文件被改**：``CONTRIBUTING`` 要求"迁移只增不改"，但没有任何机器校验，
   于是老库跑的是旧内容、新库跑的是新内容，``schema_migrations`` 却一模一样。
   这里记录每个已应用文件的 sha256，内容变了就报错停下。

不做 ORM，也不解析 SQL；复杂逻辑留在 SQL 文件里。
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

import psycopg
from psycopg import ClientCursor
from psycopg.rows import dict_row

from tracerag.store.db import connect

#: 迁移互斥锁的 advisory lock key（"RAGMIGRA" 的 ASCII 值）。
MIGRATION_LOCK_KEY = 0x5241474D49475241

#: 等锁的默认上限；超过就报错，而不是无限阻塞部署。
DEFAULT_LOCK_TIMEOUT_S = 30.0


class MigrationError(RuntimeError):
    """迁移被拒绝执行：并发冲突或历史文件被改。"""


def resolve_migrations_dir(
    *,
    env_override: str | None = None,
    cwd: Path | None = None,
    package_root: Path | None = None,
) -> Path:
    """定位 ``migrations/`` 目录。

    不能只在导入时用 ``__file__`` 推算：装成 wheel 之后
    ``__file__`` 在 site-packages 里，推算出来的是
    ``/usr/local/lib/python3.12/migrations``——容器里就是这么炸的。

    顺序：显式环境变量 → 当前工作目录 → **wheel 内置副本** → 源码树的仓库根。
    内置副本由 ``pyproject.toml`` 的 ``force-include`` 打进
    ``tracerag/migrations``，这样 ``pip install`` 之后也能直接迁移。

    关键字参数只给测试用，生产调用不传。
    """
    configured = env_override if env_override is not None else os.environ.get(
        "TRACERAG_MIGRATIONS_DIR"
    )
    if configured:
        return Path(configured)

    base = cwd if cwd is not None else Path.cwd()
    cwd_candidate = base / "migrations"
    if cwd_candidate.is_dir():
        return cwd_candidate

    root = package_root if package_root is not None else Path(__file__).resolve().parents[1]
    packaged_candidate = root / "migrations"
    if packaged_candidate.is_dir():
        return packaged_candidate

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

# 老库的 schema_migrations 没有 checksum 列，这里幂等补上。
_ADD_CHECKSUM = """
ALTER TABLE rag.schema_migrations ADD COLUMN IF NOT EXISTS checksum text;
"""


def _migration_files(migrations_dir: Path) -> list[Path]:
    if not migrations_dir.is_dir():
        raise FileNotFoundError(f"迁移目录不存在: {migrations_dir}")
    return sorted(p for p in migrations_dir.glob("*.sql") if p.is_file())


def _file_checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def applied_versions(dsn: str) -> set[str]:
    with connect(dsn) as conn:
        conn.execute(_BOOTSTRAP)
        conn.commit()
        rows = conn.execute("SELECT version FROM rag.schema_migrations").fetchall()
    return {row["version"] for row in rows}


def _acquire_lock(conn: psycopg.Connection[dict], timeout_s: float) -> None:
    """拿会话级 advisory lock；等不到就报错。"""
    deadline = time.monotonic() + timeout_s
    while True:
        row = conn.execute(
            "SELECT pg_try_advisory_lock(%s) AS ok", (MIGRATION_LOCK_KEY,)
        ).fetchone()
        if row is not None and row["ok"]:
            return
        # 每次失败都结束当前事务，避免一次等待一直挂着一个事务
        conn.commit()
        if time.monotonic() >= deadline:
            raise MigrationError(
                f"{timeout_s:.0f}s 内没拿到迁移锁：另一个迁移进程可能正在运行。"
                "等它结束后重试，不要并行跑迁移。"
            )
        time.sleep(0.2)


def _release_lock(conn: psycopg.Connection[dict]) -> None:
    try:
        conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))
        conn.commit()
    except psycopg.Error:  # 连接已断时锁会随会话释放，这里不掩盖原始异常
        pass


def migrate(
    dsn: str,
    *,
    migrations_dir: Path | None = None,
    dry_run: bool = False,
    lock_timeout_s: float = DEFAULT_LOCK_TIMEOUT_S,
) -> list[str]:
    """执行未应用的迁移，返回本次应用的版本列表。

    ``dry_run`` 只做校验与统计，不写库（包括不回填校验和）。
    """
    root = _resolve_dir(migrations_dir)
    files = _migration_files(root)

    with psycopg.connect(
        dsn,
        row_factory=dict_row,
        cursor_factory=ClientCursor,
        autocommit=False,
        connect_timeout=10,
    ) as conn:
        _acquire_lock(conn, lock_timeout_s)
        try:
            return _apply_locked(conn, files, dry_run=dry_run)
        finally:
            _release_lock(conn)


def _apply_locked(
    conn: psycopg.Connection[dict], files: list[Path], *, dry_run: bool
) -> list[str]:
    conn.execute(_BOOTSTRAP)
    conn.execute(_ADD_CHECKSUM)
    conn.commit()
    rows = conn.execute(
        "SELECT version, checksum FROM rag.schema_migrations"
    ).fetchall()
    done: dict[str, str | None] = {
        str(row["version"]): row["checksum"] for row in rows
    }

    applied: list[str] = []
    for path in files:
        version = path.stem
        sql = path.read_text(encoding="utf-8")
        digest = hashlib.sha256(sql.encode("utf-8")).hexdigest()

        if version in done:
            stored = done[version]
            if stored is None:
                # 首次登记（本功能上线前已应用的迁移）：以当前文件为准回填。
                # 只能"首次信任"，没有基线就无法追溯历史改动。
                if not dry_run:
                    conn.execute(
                        "UPDATE rag.schema_migrations SET checksum = %s WHERE version = %s",
                        (digest, version),
                    )
                continue
            if stored != digest:
                raise MigrationError(
                    f"迁移 {version} 已应用，但文件内容已改变（{stored[:8]} → {digest[:8]}）。"
                    "迁移只增不改：请新增一个迁移文件，不要修改历史文件；"
                    "若确实要改结构，新增的迁移里写好兼容语句。"
                )
            continue

        if dry_run:
            applied.append(version)
            continue

        with conn.transaction():
            # ClientCursor 走简单查询协议，允许一个文件里有多条语句和 DO 块。
            conn.execute(sql)
            conn.execute(
                "INSERT INTO rag.schema_migrations (version, checksum) VALUES (%s, %s)",
                (version, digest),
            )
        applied.append(version)

    conn.commit()
    return applied


__all__ = [
    "DEFAULT_LOCK_TIMEOUT_S",
    "MIGRATION_LOCK_KEY",
    "MigrationError",
    "applied_versions",
    "migrate",
    "resolve_migrations_dir",
]
