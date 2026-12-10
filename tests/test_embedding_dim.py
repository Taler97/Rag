"""向量维度：解析、安装期变更、启动期校验。

需要真实 PostgreSQL 的用例在未设置 ``TRACERAG_TEST_DSN`` 时跳过；
每个用例用独立的临时 schema，不动 ``rag`` 里的真实数据。
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest

from tracerag.store.db import connect
from tracerag.store.schema import (
    EmbeddingDimError,
    assert_embedding_dim,
    embedding_column_type,
    parse_vector_type,
    set_embedding_dim,
)

DSN = os.environ.get("TRACERAG_TEST_DSN")


def _vector(dim: int) -> str:
    return "[" + ",".join(["0"] * dim) + "]"


def test_parse_vector_type_accepts_dimension_and_bare() -> None:
    assert parse_vector_type("vector(1024)") == 1024
    assert parse_vector_type(" vector(768) ") == 768
    assert parse_vector_type("vector") is None


def test_parse_vector_type_rejects_unknown_type() -> None:
    with pytest.raises(EmbeddingDimError, match="无法识别"):
        parse_vector_type("halfvec(1024)")


def test_set_embedding_dim_rejects_over_hnsw_limit() -> None:
    # 上限检查在连库之前，因此可以传 None
    with pytest.raises(EmbeddingDimError, match="HNSW"):
        set_embedding_dim(None, 2001)  # type: ignore[arg-type]


@pytest.fixture()
def scratch_schema() -> Iterator[str]:
    if not DSN:
        pytest.skip("需要 TRACERAG_TEST_DSN 指向可写测试库")
    schema = f"dimtest_{uuid.uuid4().hex[:8]}"
    with connect(DSN) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(
            f"CREATE TABLE {schema}.chunk_embeddings ("
            " chunk_id text NOT NULL,"
            " spec_id text NOT NULL,"
            " embedding vector(1024) NOT NULL,"
            " PRIMARY KEY (chunk_id, spec_id))"
        )
        conn.execute(
            f"CREATE INDEX chunk_emb_v1_idx ON {schema}.chunk_embeddings "
            "USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 200)"
        )
        conn.commit()
    try:
        yield schema
    finally:
        with connect(DSN) as conn:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")
            conn.commit()


def test_assert_detects_mismatch(scratch_schema: str) -> None:
    with connect(DSN) as conn:  # type: ignore[arg-type]
        assert assert_embedding_dim(conn, 1024, schema=scratch_schema) == 1024
        with pytest.raises(EmbeddingDimError, match="set-embedding-dim"):
            assert_embedding_dim(conn, 768, schema=scratch_schema)


def test_change_dim_rebuilds_index_and_is_idempotent(scratch_schema: str) -> None:
    with connect(DSN) as conn:  # type: ignore[arg-type]
        change = set_embedding_dim(conn, 768, schema=scratch_schema)
        conn.commit()
        assert change.changed
        assert embedding_column_type(conn, schema=scratch_schema) == "vector(768)"
        index = conn.execute(
            "SELECT to_regclass(%s) AS idx", (f"{scratch_schema}.chunk_emb_v1_idx",)
        ).fetchone()
        assert index is not None and index["idx"] is not None

        again = set_embedding_dim(conn, 768, schema=scratch_schema)
        assert not again.changed


def test_dry_run_does_not_touch_schema(scratch_schema: str) -> None:
    with connect(DSN) as conn:  # type: ignore[arg-type]
        change = set_embedding_dim(conn, 768, schema=scratch_schema, dry_run=True)
        assert change.changed
        assert embedding_column_type(conn, schema=scratch_schema) == "vector(1024)"


def test_existing_rows_require_explicit_drop(scratch_schema: str) -> None:
    with connect(DSN) as conn:  # type: ignore[arg-type]
        conn.execute(
            f"INSERT INTO {scratch_schema}.chunk_embeddings (chunk_id, spec_id, embedding)"
            " VALUES (%s, %s, %s::vector)",
            ("c1", "s1", _vector(1024)),
        )
        conn.commit()

        with pytest.raises(EmbeddingDimError, match="drop-embeddings"):
            set_embedding_dim(conn, 768, schema=scratch_schema)
        conn.rollback()

        change = set_embedding_dim(conn, 768, schema=scratch_schema, drop_embeddings=True)
        conn.commit()
        assert change.changed
        count = conn.execute(
            f"SELECT count(*) AS n FROM {scratch_schema}.chunk_embeddings"
        ).fetchone()
        assert count is not None and count["n"] == 0


def test_startup_check_passes_when_dim_matches() -> None:
    if not DSN:
        pytest.skip("需要 TRACERAG_TEST_DSN 指向可写测试库")
    from tracerag.api.app import _assert_embedding_dim
    from tracerag.core.config import Settings

    settings = Settings(database={"dsn": DSN}, models={"embedding": {"dim": 1024}})
    _assert_embedding_dim(settings)  # 不抛即通过


def test_startup_check_rejects_mismatch() -> None:
    if not DSN:
        pytest.skip("需要 TRACERAG_TEST_DSN 指向可写测试库")
    from tracerag.api.app import _assert_embedding_dim
    from tracerag.core.config import Settings

    settings = Settings(database={"dsn": DSN}, models={"embedding": {"dim": 768}})
    with pytest.raises(EmbeddingDimError, match="set-embedding-dim"):
        _assert_embedding_dim(settings)


def test_startup_check_tolerates_unreachable_database() -> None:
    from tracerag.api.app import _assert_embedding_dim
    from tracerag.core.config import Settings

    # 端口 1 上没有监听：连接被立即拒绝，只应告警而不是崩溃
    settings = Settings(
        database={"dsn": "postgresql://nobody@127.0.0.1:1/none"},
        models={"embedding": {"dim": 768}},
    )
    _assert_embedding_dim(settings)
