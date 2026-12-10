"""文档、chunk、向量与索引版本的写库。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from tracerag.chunking.models import Chunk
from tracerag.core.contracts import EmbeddingSpec
from tracerag.ir.models import DocumentIR


def _vector_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in vec) + "]"


def ensure_spec(conn: Connection[dict], spec: EmbeddingSpec) -> None:
    conn.execute(
        """
        INSERT INTO rag.embedding_specs (spec_id, spec)
        VALUES (%s, %s)
        ON CONFLICT (spec_id) DO UPDATE SET spec = EXCLUDED.spec
        """,
        (spec.spec_id, Jsonb(spec.model_dump(mode="json"))),
    )
    row = conn.execute("SELECT spec_id FROM rag.active_spec WHERE only_row").fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO rag.active_spec (only_row, spec_id) VALUES (true, %s) "
            "ON CONFLICT DO NOTHING",
            (spec.spec_id,),
        )


def get_active_spec(conn: Connection[dict]) -> str | None:
    row = conn.execute("SELECT spec_id FROM rag.active_spec WHERE only_row").fetchone()
    return str(row["spec_id"]) if row else None


def get_chunk_source(
    conn: Connection[dict], chunk_id: str, *, context: int = 1
) -> dict[str, Any] | None:
    """把一条引用还原成"原文 + 位置 + 上下文"，供 CLI 与 API 共用。

    ``context`` 是前后各取几个兄弟块（按 idx），用于在命令行里看清上下文；
    不依赖原始文件是否还在磁盘上——正文一直在库里。
    """
    row = conn.execute(
        """
        SELECT c.chunk_id, c.doc_id, c.idx, c.chunk_type, c.text, c.section_path,
               c.page_from, c.page_to, c.char_start, c.char_end, c.is_parent,
               c.parent_id, d.title, d.source_uri, d.page_count, d.parser_id
        FROM rag.chunks c
        JOIN rag.documents d ON d.doc_id = c.doc_id
        WHERE c.chunk_id = %s
        """,
        (chunk_id,),
    ).fetchone()
    if row is None:
        return None

    neighbours: list[dict[str, Any]] = []
    span = max(0, int(context))
    if span:
        rows = conn.execute(
            """
            SELECT chunk_id, idx, text
            FROM rag.chunks
            WHERE doc_id = %s AND NOT is_parent AND idx BETWEEN %s AND %s
              AND chunk_id <> %s
            ORDER BY idx
            """,
            (
                row["doc_id"],
                int(row["idx"]) - span,
                int(row["idx"]) + span,
                chunk_id,
            ),
        ).fetchall()
        neighbours = [
            {"chunk_id": str(item["chunk_id"]), "idx": int(item["idx"]), "text": item["text"]}
            for item in rows
        ]

    return {
        "chunk_id": str(row["chunk_id"]),
        "doc_id": str(row["doc_id"]),
        "idx": int(row["idx"]),
        "chunk_type": str(row["chunk_type"]),
        "is_parent": bool(row["is_parent"]),
        "parent_id": str(row["parent_id"]) if row["parent_id"] else None,
        "text": str(row["text"]),
        "document": {
            "title": row["title"],
            "source_uri": row["source_uri"],
            "page_count": int(row["page_count"]),
            "parser_id": row["parser_id"],
        },
        # 位置：section_path 对所有格式都有意义；页码与字符区间只对有分页/偏移的块存在
        "location": {
            "section_path": [str(x) for x in (row["section_path"] or [])],
            "page_from": int(row["page_from"]),
            "page_to": int(row["page_to"]),
            "char_start": int(row["char_start"]) if row["char_start"] is not None else None,
            "char_end": int(row["char_end"]) if row["char_end"] is not None else None,
        },
        "context": neighbours,
    }


def list_documents(
    conn: Connection[dict], *, limit: int = 50, include_deleted: bool = False
) -> list[dict[str, Any]]:
    """列出文档（默认不含已删除）；子块数用于判断"这份到底进没进索引"。"""
    where = "" if include_deleted else "WHERE d.status <> 'deleted'"
    rows = conn.execute(
        f"""
        SELECT d.doc_id, d.title, d.status, d.page_count, d.mime, d.source_uri,
               d.parser_id, d.created_at,
               (
                   SELECT count(*) FROM rag.chunks c
                   WHERE c.doc_id = d.doc_id AND NOT c.is_parent
               ) AS chunk_count
        FROM rag.documents d
        {where}
        ORDER BY d.created_at DESC, d.doc_id
        LIMIT %s
        """,
        (limit,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_document(conn: Connection[dict], doc_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT doc_id, title, status, source_uri, source_original_uri, mime,
               page_count, parser_id, content_hash
        FROM rag.documents WHERE doc_id = %s
        """,
        (doc_id,),
    ).fetchone()
    return dict(row) if row else None


def soft_delete_documents(conn: Connection[dict], doc_ids: Sequence[str]) -> list[str]:
    """软删：只改 status，chunk 与向量保留，历史 trace 的引用仍可解析。"""
    if not doc_ids:
        return []
    rows = conn.execute(
        """
        UPDATE rag.documents SET status = 'deleted'
        WHERE doc_id = ANY(%s) AND status <> 'deleted'
        RETURNING doc_id
        """,
        (list(doc_ids),),
    ).fetchall()
    return [str(row["doc_id"]) for row in rows]


def restore_documents(conn: Connection[dict], doc_ids: Sequence[str]) -> list[str]:
    """撤销软删（回滚用；也用于把误删的文档放回来）。"""
    if not doc_ids:
        return []
    rows = conn.execute(
        """
        UPDATE rag.documents SET status = 'indexed'
        WHERE doc_id = ANY(%s) AND status = 'deleted'
        RETURNING doc_id
        """,
        (list(doc_ids),),
    ).fetchall()
    return [str(row["doc_id"]) for row in rows]


def set_active_spec(conn: Connection[dict], spec_id: str) -> None:
    conn.execute(
        """
        INSERT INTO rag.active_spec (only_row, spec_id) VALUES (true, %s)
        ON CONFLICT (only_row) DO UPDATE SET spec_id = EXCLUDED.spec_id
        """,
        (spec_id,),
    )


def get_active_index_version(conn: Connection[dict], spec_id: str) -> str:
    """返回当前 spec 下最近一次成功构建的索引版本；没有记录时退回 spec 标识。"""
    row = conn.execute(
        """
        SELECT index_version FROM rag.index_versions
        WHERE spec_id = %s AND status = 'active'
        ORDER BY built_at DESC
        LIMIT 1
        """,
        (spec_id,),
    ).fetchone()
    return str(row["index_version"]) if row else f"idx-{spec_id}"


def replace_document(
    conn: Connection[dict],
    *,
    ir: DocumentIR,
    chunks: list[Chunk],
    vectors: Sequence[Sequence[float] | None],
    source_uri: str,
    content_hash: str,
    spec_id: str,
    chunker_version: str,
    chunk_params: dict[str, Any],
    source_original_uri: str | None = None,
    owner_id: str | None = None,
) -> int:
    """单事务替换一份文档的正文与子块向量。"""
    if len(chunks) != len(vectors):
        raise ValueError(f"chunk 数 {len(chunks)} 与向量数 {len(vectors)} 不一致")
    dim = next((len(v) for v in vectors if v is not None), 0)

    with conn.transaction():
        conn.execute("DELETE FROM rag.documents WHERE doc_id = %s", (ir.doc_id,))
        conn.execute(
            """
            INSERT INTO rag.documents (
                doc_id, doc_version, source_uri, source_original_uri, mime, page_count,
                parser_id, parser_version, ir_version, content_hash, status, owner_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'indexed', %s)
            """,
            (
                ir.doc_id,
                ir.doc_version,
                source_uri,
                source_original_uri or source_uri,
                ir.source_mime,
                ir.page_count,
                ir.provenance.parser_id,
                ir.provenance.parser_version,
                ir.ir_version,
                content_hash,
                owner_id,
            ),
        )

        chunk_rows = [
            (
                chunk.chunk_id,
                chunk.doc_id,
                chunk.doc_version,
                chunk.index,
                chunk.type.value,
                chunk.text,
                chunk.section_path,
                chunk.page_from,
                chunk.page_to,
                chunk.char_start,
                chunk.char_end,
                chunk.token_count,
                chunk.is_parent,
                chunk.parent_id,
                Jsonb(chunk.meta),
                chunker_version,
                Jsonb(chunk_params),
            )
            for chunk in chunks
        ]
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO rag.chunks (
                    chunk_id, doc_id, doc_version, idx, chunk_type, text, section_path,
                    page_from, page_to, char_start, char_end, token_count, is_parent,
                    parent_id, meta, chunker_version, chunk_params
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s)
                """,
                chunk_rows,
            )

            # 词法召回的词频（只给子块）。同一事务内写入，删除文档时随外键级联清理。
            from tracerag.store.lexical import write_chunk_terms

            write_chunk_terms(
                conn,
                chunks=[
                    (chunk.chunk_id, chunk.doc_id, chunk.text)
                    for chunk in chunks
                    if not chunk.is_parent
                ],
            )

            embedding_rows = [
                (chunk.chunk_id, spec_id, _vector_literal(vec))
                for chunk, vec in zip(chunks, vectors, strict=True)
                if vec is not None
            ]
            if embedding_rows:
                cur.executemany(
                    """
                    INSERT INTO rag.chunk_embeddings (chunk_id, spec_id, embedding)
                    VALUES (%s, %s, %s::vector)
                    ON CONFLICT (chunk_id, spec_id)
                    DO UPDATE SET embedding = EXCLUDED.embedding
                    """,
                    embedding_rows,
                )

        # 同一 spec 下切分/解析变化也必须生成新的索引版本，否则 trace 无法归因。
        index_version = f"idx-{spec_id}-{chunker_version}-{ir.provenance.parser_version}"
        conn.execute(
            """
            INSERT INTO rag.index_versions (
                index_version, spec_id, chunker_version, parser_version, kind, status
            )
            VALUES (%s, %s, %s, %s, 'hnsw', 'active')
            ON CONFLICT (index_version)
            DO UPDATE SET built_at = now(), status = 'active'
            """,
            (index_version, spec_id, chunker_version, ir.provenance.parser_version),
        )

    if dim == 0:
        raise ValueError("没有任何子块向量，拒绝写入空索引")
    return len(chunks)


__all__ = [
    "ensure_spec",
    "get_active_index_version",
    "get_active_spec",
    "get_chunk_source",
    "list_documents",
    "get_document",
    "soft_delete_documents",
    "restore_documents",
    "replace_document",
    "set_active_spec",
]
