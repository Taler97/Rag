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
                parser_id, parser_version, ir_version, content_hash, status
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'indexed')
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
                    page_from, page_to, token_count, is_parent, parent_id, meta,
                    chunker_version, chunk_params
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                chunk_rows,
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
    "replace_document",
    "set_active_spec",
]
