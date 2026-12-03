"""qrels locator → 当前索引 chunk 的映射。

qrels 以 ``doc_content_hash + page + char range`` 锚定，不绑定 chunk_id；
切分变化后只要文档内容不变，标注仍然可用。chunk 的字符区间由
``chunking.structure`` 写入 ``meta.char_spans``（页面文本按阅读顺序、换行连接、
丢弃页眉页脚）。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from psycopg import Connection

from tracerag.eval.datasets import Qrel


@dataclass(frozen=True)
class QrelResolution:
    """一条 qrels 的映射结果；``reason`` 只在未解析时给出。"""

    query_id: str
    chunk_ids: set[str] = field(default_factory=set)
    unresolved: int = 0
    reason: str | None = None


def span_overlaps(
    spans: list[dict[str, Any]],
    *,
    page: int,
    char_start: int,
    char_end: int,
) -> bool:
    """``[char_start, char_end)`` 与任一 span 是否相交。"""
    if char_end <= char_start:
        return False
    for span in spans:
        if int(span.get("page", -1)) != page:
            continue
        start = int(span.get("start", 0))
        end = int(span.get("end", 0))
        if end > char_start and start < char_end:
            return True
    return False


def _meta_spans(meta: Any) -> list[dict[str, Any]]:
    if not isinstance(meta, dict):
        return []
    spans = meta.get("char_spans")
    if not isinstance(spans, list):
        return []
    return [span for span in spans if isinstance(span, dict) and "page" in span]


def resolve_qrels(conn: Connection[dict], qrels: list[Qrel]) -> dict[str, QrelResolution]:
    """把 qrels 映射到当前索引下的子块。

    没有 ``char_spans`` 的历史 chunk 不会被“猜”到某个块上；这类 qrels 进入
    ``unresolved``，调用方应显式报告，而不是静默把命中率算成 0。
    """
    if not qrels:
        return {}

    hashes = sorted({qrel.doc_content_hash for qrel in qrels})
    documents = conn.execute(
        "SELECT doc_id, content_hash FROM rag.documents WHERE content_hash = ANY(%s)",
        (hashes,),
    ).fetchall()
    doc_by_hash = {str(row["content_hash"]).strip(): str(row["doc_id"]) for row in documents}
    doc_ids = sorted(set(doc_by_hash.values()))

    chunks_by_doc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if doc_ids:
        rows = conn.execute(
            """
            SELECT chunk_id, doc_id, page_from, page_to, meta
            FROM rag.chunks
            WHERE doc_id = ANY(%s) AND is_parent = false
            """,
            (doc_ids,),
        ).fetchall()
        for row in rows:
            chunks_by_doc[str(row["doc_id"])].append(dict(row))

    grouped: dict[str, list[Qrel]] = defaultdict(list)
    for qrel in qrels:
        grouped[qrel.query_id].append(qrel)

    resolved: dict[str, QrelResolution] = {}
    for query_id, items in grouped.items():
        chunk_ids: set[str] = set()
        unresolved = 0
        reasons: list[str] = []
        for qrel in items:
            doc_id = doc_by_hash.get(qrel.doc_content_hash.strip())
            if doc_id is None:
                unresolved += 1
                reasons.append("document_not_found")
                continue
            if qrel.char_end <= qrel.char_start or qrel.page <= 0:
                unresolved += 1
                reasons.append("invalid_locator")
                continue
            matched = False
            for chunk in chunks_by_doc.get(doc_id, []):
                spans = _meta_spans(chunk.get("meta"))
                if span_overlaps(
                    spans,
                    page=qrel.page,
                    char_start=qrel.char_start,
                    char_end=qrel.char_end,
                ):
                    chunk_ids.add(str(chunk["chunk_id"]))
                    matched = True
            if not matched:
                unresolved += 1
                reasons.append("no_chunk_overlap")
        resolved[query_id] = QrelResolution(
            query_id=query_id,
            chunk_ids=chunk_ids,
            unresolved=unresolved,
            reason=reasons[0] if reasons and not chunk_ids else None,
        )
    return resolved


__all__ = ["QrelResolution", "resolve_qrels", "span_overlaps"]
