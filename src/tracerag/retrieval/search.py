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
from tracerag.store.lexical import search_lexical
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

    lexical_evidences: list[Evidence] = []
    if settings.retrieval.lexical:
        lexical_rows = search_lexical(
            conn,
            query=query,
            limit=recall_k or settings.retrieval.recall_k,
            candidates=settings.retrieval.lexical_candidates,
            k1=settings.retrieval.bm25_k1,
            b=settings.retrieval.bm25_b,
            doc_ids=doc_ids,
        )
        lexical_evidences = [row_to_evidence(row) for row in lexical_rows]
        # 候选快照按 chunk 去重合并，trace 里能看到两条通道各自的贡献
        known = {item.chunk_id for item in candidates}
        candidates.extend(
            item for item in lexical_evidences if item.chunk_id not in known
        )

    # 词法的**默认**用法是扩召回而不是另排一套顺序：把并集交给重排器，
    # 顺序仍由交叉编码器决定。否则两套打分互相拉扯，hit@1 反而会掉
    # （实测：纯重排 0.79 → 词法+R同样权重 0.687）。
    pool = list(candidates)

    reranked = searched
    if reranker is not None and pool:
        ranked = reranker.rerank(
            query,
            [item.text for item in pool],
            top_n=rerank_top_n or settings.retrieval.rerank_top_n,
        )
        evidences = [
            pool[index].model_copy(update={"rerank_score": score})
            for index, score in ranked
        ]
        if settings.retrieval.lexical and settings.retrieval.rerank_fusion == "rrf":
            # 显式要求 RRF 时才把词法当成第三路名次
            evidences = rrf_fuse(
                candidates,
                evidences,
                dense_weight=settings.retrieval.rrf_dense_weight,
                rerank_weight=settings.retrieval.rrf_rerank_weight,
                lexical=lexical_evidences,
                lexical_weight=settings.retrieval.rrf_lexical_weight,
                k=settings.retrieval.rrf_k,
            )
        elif settings.retrieval.rerank_fusion == "rrf":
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
    elif pool:
        # 没有重排器时按两路 RRF 融合（词法参与排序）
        evidences = (
            rrf_fuse(
                candidates,
                [],
                dense_weight=settings.retrieval.rrf_dense_weight,
                lexical=lexical_evidences,
                lexical_weight=settings.retrieval.rrf_lexical_weight,
                k=settings.retrieval.rrf_k,
            )
            if lexical_evidences
            else evidences
        )
        if not lexical_evidences:
            evidences.sort(key=lambda item: item.vec_score or 0.0, reverse=True)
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
