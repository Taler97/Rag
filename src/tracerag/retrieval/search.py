"""在线检索编排：向量召回 → 精排 → 父块回带。

支持多个数据源（公共语料库 + 用户上传库）：分别召回后合并候选，
**只跑一次精排**，父块回带按各自连接取。
"""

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


@dataclass(frozen=True)
class Source:
    """一个可检索的库；``owner_id`` 非空时只取该属主的文档。"""

    conn: Connection[dict]
    owner_id: str | None = None


def _recall(
    source: Source,
    *,
    vector: list[float],
    query: str,
    settings: Settings,
    recall_k: int,
    doc_ids: list[str] | None,
) -> tuple[list[Evidence], list[Evidence]]:
    """单库召回：返回 (dense 证据, 词法证据)。"""
    spec_id = get_active_spec(source.conn)
    if not spec_id:
        raise RuntimeError("rag.active_spec 为空，请先执行入库")
    rows = search_dense(
        source.conn,
        vector=vector,
        spec_id=spec_id,
        limit=recall_k,
        doc_ids=doc_ids,
        owner_id=source.owner_id,
    )
    dense = [row_to_evidence(row) for row in rows]

    lexical: list[Evidence] = []
    if settings.retrieval.lexical:
        lexical_rows = search_lexical(
            source.conn,
            query=query,
            limit=recall_k,
            candidates=settings.retrieval.lexical_candidates,
            k1=settings.retrieval.bm25_k1,
            b=settings.retrieval.bm25_b,
            doc_ids=doc_ids,
        )
        lexical = [row_to_evidence(row) for row in lexical_rows]
    return dense, lexical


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
    """单库检索（CLI / 评测 / 旧调用方）。"""
    return retrieve_multi(
        [Source(conn)],
        query=query,
        embedder=embedder,
        reranker=reranker,
        settings=settings,
        top_k=top_k,
        recall_k=recall_k,
        rerank_top_n=rerank_top_n,
        doc_ids=doc_ids,
    )


def retrieve_multi(
    sources: list[Source],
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
    """多库检索：各库召回 → 合并去重 → 一次精排 → 各自回带父块。

    空库（无 ``active_spec``，例如用户还没上传过文档）直接跳过；
    有索引但 spec 与 embedder 不一致时仍然报错——那说明配置用错了模型。
    """
    active: list[Source] = []
    for source in sources:
        spec_id = get_active_spec(source.conn)
        if not spec_id:
            continue
        if spec_id != embedder.spec.spec_id:
            raise ValueError(
                f"embedder 向量空间 {embedder.spec.spec_id} 与索引 {spec_id} 不一致"
            )
        active.append(source)
    if not active:
        raise RuntimeError("rag.active_spec 为空，请先执行入库")

    started = perf_counter()
    vector = embedder.embed_query(query)
    embedded = perf_counter()

    limit = recall_k or settings.retrieval.recall_k
    candidates: list[Evidence] = []
    lexical_all: list[Evidence] = []
    chunk_conn: dict[str, Connection[dict]] = {}
    seen: set[str] = set()
    for source in active:
        dense, lexical = _recall(
            source,
            vector=vector,
            query=query,
            settings=settings,
            recall_k=limit,
            doc_ids=doc_ids,
        )
        for item in dense + lexical:
            chunk_conn.setdefault(item.chunk_id, source.conn)
        for item in dense:
            if item.chunk_id not in seen:
                seen.add(item.chunk_id)
                candidates.append(item)
        lexical_all.extend(item for item in lexical if item.chunk_id not in seen)
        seen.update(item.chunk_id for item in lexical)

    searched = perf_counter()
    evidences = list(candidates)

    # 词法的默认用法是扩召回而不是另排一套顺序：并集交给重排器。
    pool = list(candidates)
    if lexical_all:
        known = {item.chunk_id for item in pool}
        pool.extend(item for item in lexical_all if item.chunk_id not in known)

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
            evidences = rrf_fuse(
                candidates,
                evidences,
                dense_weight=settings.retrieval.rrf_dense_weight,
                rerank_weight=settings.retrieval.rrf_rerank_weight,
                lexical=lexical_all,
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
            raise ValueError(f"未知 rerank_fusion: {settings.retrieval.rerank_fusion}")
        reranked = perf_counter()
    elif pool:
        evidences = (
            rrf_fuse(
                candidates,
                [],
                dense_weight=settings.retrieval.rrf_dense_weight,
                lexical=lexical_all,
                lexical_weight=settings.retrieval.rrf_lexical_weight,
                k=settings.retrieval.rrf_k,
            )
            if lexical_all
            else evidences
        )
        if not lexical_all:
            evidences.sort(key=lambda item: item.vec_score or 0.0, reverse=True)
    else:
        evidences.sort(key=lambda item: item.vec_score or 0.0, reverse=True)

    selected = evidences[: top_k or settings.retrieval.top_k]

    # 父块按所在库分组回带（公共库与用户库可能各有一份）。
    by_conn: dict[int, list[str]] = {}
    conns: dict[int, Connection[dict]] = {}
    for item in selected:
        if not item.parent_id:
            continue
        conn = chunk_conn.get(item.chunk_id, active[0].conn)
        by_conn.setdefault(id(conn), []).append(item.parent_id)
        conns[id(conn)] = conn
    parents: dict[str, str] = {}
    for key, ids in by_conn.items():
        parents.update(fetch_parents(conns[key], ids))
    selected = [
        item.model_copy(update={"parent_text": parents.get(item.parent_id or "", "")})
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


__all__ = ["RetrievalResult", "Source", "retrieve", "retrieve_multi"]
