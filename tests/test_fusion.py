from __future__ import annotations

from tracerag.core.contracts import Evidence
from tracerag.retrieval.fusion import rrf_fuse


def _ev(chunk_id: str, rerank: float = 0.0) -> Evidence:
    return Evidence(
        chunk_id=chunk_id,
        doc_id="d1",
        idx=0,
        text=chunk_id,
        page_from=1,
        page_to=1,
        rerank_score=rerank,
    )


def test_rrf_fuse_prefers_both_lists() -> None:
    dense = [_ev("a"), _ev("b"), _ev("c")]
    rerank = [_ev("c", 0.9), _ev("b", 0.8), _ev("a", 0.7)]
    fused = rrf_fuse(dense, rerank, dense_weight=1.0, rerank_weight=2.0, k=60)
    assert [item.chunk_id for item in fused] == ["c", "b", "a"]
    assert fused[0].rrf_score is not None


def test_rrf_fuse_falls_back_without_rerank() -> None:
    dense = [_ev("a"), _ev("b")]
    assert [item.chunk_id for item in rrf_fuse(dense, [])] == ["a", "b"]
