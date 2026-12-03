"""在线检索编排：向量召回 → 精排 → 父块回带。"""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter

from psycopg import Connection

from tracerag.core.config import Settings
from tracerag.core.contracts import Evidence
from tracerag.providers.embedding import Embedder
from tracerag.providers.rerank import Reranker
from tracerag.retrieval.fusion import rrf_fuse
from tracerag.store.documents import get_active_spec
from tracerag.store.search import fetch_parents, row_to_evidence, search_dense


@dataclass(frozen=True)
class RetrievalResult:
    """一次检索的完整快照：精排后的证据、召回全集、分阶段延迟。"""

    evidence: list[Evidence]
    candidates: list[Evidence]
    latency_ms: dict[str, float]


def retrieve(
    conn: Connection[dict],
    *,
    query: str,
    embedder: Embedder,
    reranker: Reranker | None,
    settings: Settings,
    top_k: int | None = None,
    recall_k: int | None = None,
    rerank_top_n: int | None = None,
    doc_ids: list[str] | None = None,
) -> RetrievalResult:
    spec_id = get_active_spec(conn)
    if not spec_id:
        raise RuntimeError("rag.active_spec 为空，请先执行入库")
    if spec_id != embedder.spec.spec_id:
        raise ValueError(
            f"embedder 向量空间 {embedder.spec.spec_id} 与索引 {spec_id} 不一致"
        )

    started = perf_counter()
    vector = embedder.embed_query(query)
    embedded = perf_counter()

    rows = search_dense(
        conn,
        vector=vector,
        spec_id=spec_id,
        limit=recall_k or settings.retrieval.recall_k,
        doc_ids=doc_ids,
    )
    searched = perf_counter()
    evidences = [row_to_evidence(row) for row in rows]
    # 召回全集用于 trace / shadow；精排只改变 selected，不改写候选快照。
    candidates = list(evidences)

    reranked = searched
    if reranker is not None and evidences:
        ranked = reranker.rerank(
            query,
            [item.text for item in evidences],
            top_n=rerank_top_n or settings.retrieval.rerank_top_n,
        )
        evidences = [
            evidences[index].model_copy(update={"rerank_score": score})
            for index, score in ranked
        ]
        if settings.retrieval.rerank_fusion == "rrf":
            evidences = rrf_fuse(
                candidates,
                evidences,
                dense_weight=settings.retrieval.rrf_dense_weight,
                rerank_weight=settings.retrieval.rrf_rerank_weight,
                k=settings.retrieval.rrf_k,
            )
        elif settings.retrieval.rerank_fusion != "rerank":
            raise ValueError(
                f"未知 rerank_fusion: {settings.retrieval.rerank_fusion}"
            )
        reranked = perf_counter()
    else:
        evidences.sort(key=lambda item: item.vec_score or 0.0, reverse=True)

    selected = evidences[: top_k or settings.retrieval.top_k]
    parent_ids = [item.parent_id for item in selected if item.parent_id]
    parents = fetch_parents(conn, parent_ids)
    selected = [
        item.model_copy(update={"parent_text": parents.get(item.parent_id or "")})
        if item.parent_id
        else item
        for item in selected
    ]

    finished = perf_counter()
    latency = {
        "embed_ms": round((embedded - started) * 1000, 2),
        "search_ms": round((searched - embedded) * 1000, 2),
        "rerank_ms": round((reranked - searched) * 1000, 2),
        "total_ms": round((finished - started) * 1000, 2),
    }
    return RetrievalResult(evidence=selected, candidates=candidates, latency_ms=latency)


__all__ = ["RetrievalResult", "retrieve"]
