"""候选融合：dense / 词法(BM25) / rerank 名次做加权 RRF。"""

from __future__ import annotations

from tracerag.core.contracts import Evidence


def rrf_fuse(
    dense: list[Evidence],
    reranked: list[Evidence],
    *,
    dense_weight: float = 1.0,
    rerank_weight: float = 2.0,
    lexical: list[Evidence] | None = None,
    lexical_weight: float = 1.0,
    k: int = 60,
) -> list[Evidence]:
    """按名次融合；返回按 rrf_score 降序的新列表。

    词法通道可选：没有检索到结果时既不影响排序，也不改变原有行为。
    """
    lexical = lexical or []
    if not dense and not reranked:
        return list(lexical)
    scores: dict[str, float] = {}
    by_id: dict[str, Evidence] = {}
    for rank, item in enumerate(dense, start=1):
        by_id[item.chunk_id] = item
        scores[item.chunk_id] = scores.get(item.chunk_id, 0.0) + dense_weight / (k + rank)
    for rank, item in enumerate(reranked, start=1):
        by_id[item.chunk_id] = item
        scores[item.chunk_id] = scores.get(item.chunk_id, 0.0) + rerank_weight / (k + rank)
    for rank, item in enumerate(lexical, start=1):
        existing = by_id.get(item.chunk_id)
        # 同一块同时被两条通道命中时，保留已有对象，只把 lex_score 补上
        by_id[item.chunk_id] = (
            existing.model_copy(update={"lex_score": item.lex_score})
            if existing is not None
            else item
        )
        scores[item.chunk_id] = (
            scores.get(item.chunk_id, 0.0) + lexical_weight / (k + rank)
        )
    ordered = sorted(
        scores.items(),
        key=lambda pair: (
            pair[1],
            by_id[pair[0]].rerank_score or 0.0,
            by_id[pair[0]].lex_score or 0.0,
        ),
        reverse=True,
    )
    return [
        by_id[chunk_id].model_copy(update={"rrf_score": round(score, 8)})
        for chunk_id, score in ordered
    ]


__all__ = ["rrf_fuse"]
