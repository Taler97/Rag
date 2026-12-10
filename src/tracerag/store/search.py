"""向量召回与父块回带。"""

from __future__ import annotations

from typing import Any

from psycopg import Connection, sql

from tracerag.core.contracts import Evidence

_EVIDENCE_COLUMNS = sql.SQL(
    """
    c.chunk_id, c.doc_id, c.doc_version, c.idx, c.chunk_type, c.text,
    c.section_path, c.page_from, c.page_to, c.parent_id, c.meta
    """
)


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in vec) + "]"


def search_dense(
    conn: Connection[dict],
    *,
    vector: list[float],
    spec_id: str,
    limit: int,
    doc_ids: list[str] | None = None,
    owner_id: str | None = None,
) -> list[dict[str, Any]]:
    extra: sql.Composable = sql.SQL("")
    params: list[object] = []
    if doc_ids:
        extra = sql.SQL("AND c.doc_id = ANY(%s)")
        params.append(doc_ids)
    if owner_id is not None:
        extra = sql.SQL("{} AND d.owner_id = %s").format(extra)
        params.append(owner_id)

    query = sql.SQL(
        """
        SELECT {columns}, 1 - (e.embedding <=> %s::vector) AS vec_score
        FROM rag.chunk_embeddings e
        JOIN rag.chunks c ON c.chunk_id = e.chunk_id
        JOIN rag.documents d ON d.doc_id = c.doc_id
        WHERE e.spec_id = %s AND c.is_parent = false
          AND d.status <> 'deleted'
        {extra}
        ORDER BY e.embedding <=> %s::vector
        LIMIT %s
        """
    ).format(columns=_EVIDENCE_COLUMNS, extra=extra)
    literal = _vector_literal(vector)
    rows = conn.execute(query, [literal, spec_id, *params, literal, limit]).fetchall()
    return list(rows)


def fetch_parents(conn: Connection[dict], parent_ids: list[str]) -> dict[str, str]:
    ids = [pid for pid in parent_ids if pid]
    if not ids:
        return {}
    rows = conn.execute(
        "SELECT chunk_id, text FROM rag.chunks WHERE chunk_id = ANY(%s)",
        (ids,),
    ).fetchall()
    return {str(row["chunk_id"]): str(row["text"]) for row in rows}


def fetch_chunks(conn: Connection[dict], chunk_ids: list[str]) -> dict[str, Evidence]:
    """按 id 取证据正文；用于归因反事实重放，不改写检索层契约。"""
    ids = [chunk_id for chunk_id in chunk_ids if chunk_id]
    if not ids:
        return {}
    rows = conn.execute(
        """
        SELECT chunk_id, doc_id, idx, text, section_path, page_from, page_to, parent_id
        FROM rag.chunks
        WHERE chunk_id = ANY(%s)
        """,
        (ids,),
    ).fetchall()
    return {str(row["chunk_id"]): row_to_evidence(dict(row)) for row in rows}


def row_to_evidence(row: dict[str, Any]) -> Evidence:
    return Evidence(
        chunk_id=str(row["chunk_id"]),
        doc_id=str(row["doc_id"]),
        idx=int(row["idx"]),
        text=str(row["text"]),
        section_path=[str(x) for x in (row.get("section_path") or [])],
        page_from=int(row["page_from"]),
        page_to=int(row["page_to"]),
        parent_id=str(row["parent_id"]) if row.get("parent_id") else None,
        vec_score=float(row["vec_score"]) if row.get("vec_score") is not None else None,
        lex_score=float(row["lex_score"]) if row.get("lex_score") is not None else None,
    )


__all__ = ["fetch_chunks", "fetch_parents", "row_to_evidence", "search_dense"]
