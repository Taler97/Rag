"""向量列的维度：安装期设置 + 启动期校验。

迁移 ``0001`` 把列定为 ``vector(1024)``；客户换 embedding 模型（1536 / 768…）时
不能改已合并的迁移，也不必改检索代码——写入与查询用的都是 ``%s::vector``
（无维度 cast），所以只需要换列类型并重建索引。

一个库一个维度：换模型本来就要重建索引（新 ``spec_id``），蓝绿走独立库。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from psycopg import Connection, sql

DEFAULT_SCHEMA = "rag"
TABLE = "chunk_embeddings"
COLUMN = "embedding"
INDEX_NAME = "chunk_emb_v1_idx"
#: pgvector 的 HNSW 对 vector 的上限是 2000 维（halfvec 为 4000）。
HNSW_MAX_DIMS = 2000


class EmbeddingDimError(RuntimeError):
    """列维度无法设置，或与配置不一致。"""


@dataclass(frozen=True)
class DimChange:
    """一次维度变更的结果；``actions`` 是给人看的执行记录。"""

    actions: list[str]
    changed: bool


def parse_vector_type(column_type: str) -> int | None:
    """``vector(1024)`` → 1024；``vector``（无维度）→ None。"""
    match = re.fullmatch(r"vector(?:\((\d+)\))?", column_type.strip())
    if match is None:
        raise EmbeddingDimError(f"无法识别的向量列类型：{column_type!r}")
    return int(match.group(1)) if match.group(1) else None


def embedding_column_type(conn: Connection[dict], *, schema: str = DEFAULT_SCHEMA) -> str:
    row = conn.execute(
        """
        SELECT format_type(a.atttypid, a.atttypmod) AS column_type
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %s AND c.relname = %s AND a.attname = %s
          AND a.attnum > 0 AND NOT a.attisdropped
        """,
        (schema, TABLE, COLUMN),
    ).fetchone()
    if row is None:
        raise EmbeddingDimError(f"{schema}.{TABLE}.{COLUMN} 不存在；先执行 tracerag migrate")
    return str(row["column_type"])


def embedding_row_count(conn: Connection[dict], *, schema: str = DEFAULT_SCHEMA) -> int:
    row = conn.execute(
        sql.SQL("SELECT count(*) AS n FROM {}.{}").format(
            sql.Identifier(schema), sql.Identifier(TABLE)
        )
    ).fetchone()
    return int(row["n"]) if row else 0


def assert_embedding_dim(
    conn: Connection[dict], expected: int, *, schema: str = DEFAULT_SCHEMA
) -> int:
    """校验列维度与配置一致；不一致时抛出带修复命令的错误。"""
    actual = parse_vector_type(embedding_column_type(conn, schema=schema))
    if actual == expected:
        return actual
    fix = f"tracerag db set-embedding-dim --dim {expected} --drop-embeddings"
    if actual is None:
        raise EmbeddingDimError(
            f"{schema}.{TABLE}.{COLUMN} 没有维度约束，配置要求 {expected} 维；"
            f"执行 `{fix}` 后重建索引。"
        )
    raise EmbeddingDimError(
        f"{schema}.{TABLE}.{COLUMN} 是 vector({actual})，配置要求 {expected} 维；"
        f"执行 `{fix}` 后重建索引（现有向量会全部重算）。"
    )


def _embedding_indexes(
    conn: Connection[dict], *, schema: str = DEFAULT_SCHEMA
) -> list[tuple[str, str]]:
    """返回依赖 embedding 列的非主键索引：(名字, 建索引语句)。"""
    rows = conn.execute(
        """
        SELECT ic.relname AS index_name, pg_get_indexdef(i.indexrelid) AS ddl
        FROM pg_index i
        JOIN pg_class ic ON ic.oid = i.indexrelid
        JOIN pg_attribute a
          ON a.attrelid = i.indrelid AND a.attname = %s
         AND a.attnum = ANY (string_to_array(i.indkey::text, ' ')::smallint[])
        WHERE i.indrelid = %s::regclass
          AND NOT i.indisprimary
        ORDER BY 1
        """,
        (COLUMN, f"{schema}.{TABLE}"),
    ).fetchall()
    return [(str(row["index_name"]), str(row["ddl"])) for row in rows]


def set_embedding_dim(
    conn: Connection[dict],
    dim: int,
    *,
    schema: str = DEFAULT_SCHEMA,
    drop_embeddings: bool = False,
    dry_run: bool = False,
    hnsw_m: int = 16,
    hnsw_ef_construction: int = 200,
) -> DimChange:
    """把向量列改成 ``vector(dim)`` 并重建 HNSW 索引。

    有数据时必须显式 ``drop_embeddings=True``：换维度意味着旧向量全部失效，
    清空的是 embeddings，chunks / documents 不动。
    """
    if not 1 <= dim <= HNSW_MAX_DIMS:
        raise EmbeddingDimError(
            f"维度 {dim} 超出 HNSW 索引上限 {HNSW_MAX_DIMS}；"
            "请降维（如 Matryoshka / 截断）或改用 halfvec（需另行评估）。"
        )
    current = parse_vector_type(embedding_column_type(conn, schema=schema))
    if current == dim:
        return DimChange([f"{schema}.{TABLE}.{COLUMN} 已是 vector({dim})，无需变更"], False)

    rows = embedding_row_count(conn, schema=schema)
    if rows and not drop_embeddings:
        raise EmbeddingDimError(
            f"表里有 {rows} 条向量，换维度会让它们全部失效；"
            "确认要重建请加 --drop-embeddings（chunks / documents 不受影响）。"
        )

    indexes = _embedding_indexes(conn, schema=schema)
    actions = [
        f"当前列类型：{f'vector({current})' if current is not None else 'vector（无维度）'}",
        f"目标列类型：vector({dim})",
        f"受影响索引：{[name for name, _ in indexes] or '无'}",
        f"将清空的向量行数：{rows}",
    ]
    if dry_run:
        actions.append("dry-run：未执行任何 DDL")
        return DimChange(actions, True)

    table = sql.Identifier(schema, TABLE)
    for name, _ddl in indexes:
        conn.execute(
            sql.SQL("DROP INDEX IF EXISTS {}.{}").format(
                sql.Identifier(schema), sql.Identifier(name)
            )
        )
        actions.append(f"已删除索引 {name}")

    if rows:
        conn.execute(sql.SQL("DELETE FROM {}").format(table))
        actions.append(f"已清空 {rows} 条向量")

    dim_sql = sql.SQL(str(int(dim)))
    conn.execute(
        sql.SQL("ALTER TABLE {} ALTER COLUMN {} TYPE vector({}) USING {}::vector({})").format(
            table,
            sql.Identifier(COLUMN),
            dim_sql,
            sql.Identifier(COLUMN),
            dim_sql,
        )
    )
    actions.append(f"已变更列类型为 vector({dim})")

    occupied = conn.execute(
        "SELECT to_regclass(%s) IS NOT NULL AS exists", (f"{schema}.{INDEX_NAME}",)
    ).fetchone()
    if occupied and occupied["exists"]:
        raise EmbeddingDimError(
            f"索引名 {schema}.{INDEX_NAME} 已被其他表占用；请先手工重命名或删除该索引。"
        )

    conn.execute(
        sql.SQL(
            "CREATE INDEX {idx} ON {table} USING hnsw ({col} vector_cosine_ops) "
            "WITH (m = {m}, ef_construction = {ef})"
        ).format(
            idx=sql.Identifier(INDEX_NAME),
            table=table,
            col=sql.Identifier(COLUMN),
            m=sql.Literal(int(hnsw_m)),
            ef=sql.Literal(int(hnsw_ef_construction)),
        )
    )
    conn.execute(sql.SQL("ANALYZE {}").format(table))
    actions.append(
        f"已重建索引 {INDEX_NAME}（m={int(hnsw_m)}, ef_construction={int(hnsw_ef_construction)}）"
    )
    return DimChange(actions, True)


__all__ = [
    "DEFAULT_SCHEMA",
    "DimChange",
    "EmbeddingDimError",
    "assert_embedding_dim",
    "embedding_column_type",
    "embedding_row_count",
    "parse_vector_type",
    "set_embedding_dim",
]
