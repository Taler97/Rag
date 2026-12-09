"""迁移器加固：并发锁与历史文件校验和（需要真实 PostgreSQL）。"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import psycopg
import pytest

from tracerag.store.migrate import MIGRATION_LOCK_KEY, MigrationError, migrate

DSN = os.environ.get("TRACERAG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")

ROOT = Path(__file__).resolve().parents[1]


def _copy_migrations(tmp_path: Path) -> Path:
    target = tmp_path / "migrations"
    shutil.copytree(ROOT / "migrations", target)
    return target


def _checksums(dsn: str) -> dict[str, str | None]:
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT version, checksum FROM rag.schema_migrations"
        ).fetchall()
    return {str(version): checksum for version, checksum in rows}


def test_checksums_are_recorded_for_applied_migrations(tmp_path: Path) -> None:
    assert DSN
    migrations = _copy_migrations(tmp_path)

    migrate(DSN, migrations_dir=migrations)

    recorded = _checksums(DSN)
    assert recorded, "测试库应已有迁移记录"
    assert all(value for value in recorded.values()), "已应用迁移应带上校验和"


def test_changed_migration_is_rejected(tmp_path: Path) -> None:
    assert DSN
    migrations = _copy_migrations(tmp_path)
    # 先登记一次，让所有已应用版本都有校验和基线
    migrate(DSN, migrations_dir=migrations)

    target = migrations / "0003_feedback.sql"
    original = target.read_text(encoding="utf-8")
    target.write_text(original + "\n-- 偷偷改一行\n", encoding="utf-8")

    with pytest.raises(MigrationError, match="只增不改"):
        migrate(DSN, migrations_dir=migrations)

    target.write_text(original, encoding="utf-8")


def test_concurrent_migration_is_rejected(tmp_path: Path) -> None:
    assert DSN
    migrations = _copy_migrations(tmp_path)

    with psycopg.connect(DSN, autocommit=True) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK_KEY,))
        try:
            with pytest.raises(MigrationError, match="迁移锁"):
                migrate(DSN, migrations_dir=migrations, lock_timeout_s=0.5)
        finally:
            holder.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK_KEY,))


def test_dry_run_reports_pending_without_applying(tmp_path: Path) -> None:
    assert DSN
    migrations = _copy_migrations(tmp_path)
    # 造一个未应用的版本，验证 dry-run 会报告但不会写库
    extra = migrations / "9999_probe_only.sql"
    extra.write_text("SELECT 1;\n", encoding="utf-8")

    pending = migrate(DSN, migrations_dir=migrations, dry_run=True)

    assert "9999_probe_only" in pending
    assert "9999_probe_only" not in _checksums(DSN)
