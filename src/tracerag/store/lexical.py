"""词法召回的存储层：写入词频、按查询词取候选并算 BM25。"""

from __future__ import annotations

from typing import Any

from psycopg import Connection, sql

# 注意：tracerag.retrieval 的 __init__ 会 import 检索编排，而检索编排又 import 本模块，
# 顶层 import 会形成环，所以分词/打分函数在函数内局部引入。

_EVIDENCE_COLUMNS = sql.SQL(
    """
    c.chunk_id, c.doc_id, c.doc_version, c.idx, c.chunk_type, c.text,
    c.section_path, c.page_from, c.page_to, c.parent_id, c.meta
    """
)


def write_chunk_terms(
    conn: Connection[dict], *, chunks: list[tuple[str, str, str]]
) -> None:
    """写入子块词频；``chunks`` 是 (chunk_id, doc_id, text)。"""
    from tracerag.retrieval.lexical import term_frequencies

    rows = []
    for chunk_id, doc_id, text in chunks:
        counts = term_frequencies(text)
        if not counts:
            continue
        length = sum(counts.values())
        rows.append((chunk_id, doc_id, length, counts))

    if not rows:
        return

    from psycopg.types.json import Jsonb

    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO rag.chunk_terms (chunk_id, doc_id, length, terms)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (chunk_id) DO UPDATE
                SET length = EXCLUDED.length, terms = EXCLUDED.terms
            """,
            [(cid, did, length, Jsonb(terms)) for cid, did, length, terms in rows],
        )


def corpus_statistics(conn: Connection[dict]) -> tuple[int, float]:
    """参与 BM25 的块数与平均长度；空库返回 (0, 1.0)。"""
    row = conn.execute(
        "SELECT count(*)::int AS n, coalesce(avg(length), 0)::float AS avg FROM rag.chunk_terms"
    ).fetchone() or {}
    total = int(row.get("n") or 0)
    average = float(row.get("avg") or 0.0)
    return total, (average if average > 0 else 1.0)


def document_frequencies(
    conn: Connection[dict], terms: list[str]
) -> dict[str, int]:
    """查询词在语料里出现于多少个块；走 GIN 索引。"""
    if not terms:
        return {}
    rows = conn.execute(
        """
        SELECT term, (SELECT count(*) FROM rag.chunk_terms ct WHERE ct.terms ? term) AS df
        FROM unnest(%s::text[]) AS term
        """,
        (list(dict.fromkeys(terms)),),
    ).fetchall()
    return {str(row["term"]): int(row["df"] or 0) for row in rows}


def search_lexical(
    conn: Connection[dict],
    *,
    query: str,
    limit: int,
    candidates: int = 500,
    k1: float = 1.2,
    b: float = 0.75,
    doc_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """BM25 召回；返回与 ``search_dense`` 同构的行，另带 ``lex_score``。"""
    from tracerag.retrieval.lexical import bm25_scores, tokenize

    query_terms = tokenize(query)
    if not query_terms:
        return []

    extra = sql.SQL("")
    params: list[object] = []
    if doc_ids:
        extra = sql.SQL("AND c.doc_id = ANY(%s)")
        params.append(doc_ids)

    query_sql = sql.SQL(
        """
        SELECT {columns}, ct.length, ct.terms
        FROM rag.chunk_terms ct
        JOIN rag.chunks c ON c.chunk_id = ct.chunk_id
        JOIN rag.documents d ON d.doc_id = c.doc_id
        WHERE c.is_parent = false
          AND d.status <> 'deleted'
          AND ct.terms ?| %s::text[]
        {extra}
        LIMIT %s
        """
    ).format(columns=_EVIDENCE_COLUMNS, extra=extra)

    rows = conn.execute(
        query_sql, [list(dict.fromkeys(query_terms)), *params, candidates]
    ).fetchall()
    if not rows:
        return []

    total, average = corpus_statistics(conn)
    dfs = document_frequencies(conn, query_terms)
    scores = bm25_scores(
        query_terms,
        [(str(row["chunk_id"]), int(row["length"]), dict(row["terms"])) for row in rows],
        document_frequencies=dfs,
        total_documents=max(total, 1),
        average_length=average,
        k1=k1,
        b=b,
    )

    scored = []
    for row in rows:
        chunk_id = str(row["chunk_id"])
        score = scores.get(chunk_id)
        if score is None:
            continue
        item = dict(row)
        item.pop("terms", None)
        item.pop("length", None)
        item["lex_score"] = round(score, 8)
        scored.append(item)

    scored.sort(key=lambda item: item["lex_score"], reverse=True)
    return scored[:limit]


__all__ = [
    "corpus_statistics",
    "document_frequencies",
    "search_lexical",
    "write_chunk_terms",
]
