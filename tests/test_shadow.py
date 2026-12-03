from __future__ import annotations

from uuid import uuid4

from tracerag.core.contracts import TraceRecord
from tracerag.eval.shadow import compare_trace, rrf_rank, summarize


def _trace() -> TraceRecord:
    return TraceRecord(
        request_id=uuid4(),
        query="测试问题",
        config_version="c1",
        index_version="i1",
        candidates=[
            {"chunk_id": "c1", "vec_score": 0.9, "rerank_score": 0.1},
            {"chunk_id": "c2", "vec_score": 0.8, "rerank_score": 0.9},
            {"chunk_id": "c3", "vec_score": 0.1, "rerank_score": 0.8},
        ],
        context=[{"chunk_id": "c1"}, {"chunk_id": "c2"}, {"chunk_id": "c3"}],
    )


def test_rrf_rank_changes_order() -> None:
    trace = _trace()
    assert rrf_rank(trace.candidates, top_k=3) == ["c2", "c1", "c3"]


def test_compare_trace_marks_gold_improvement() -> None:
    result = compare_trace(_trace(), top_k=1, gold_chunk_ids=["c2"])
    assert result.changed is True
    assert result.old_hit is False
    assert result.new_hit is True


def test_summarize_counts() -> None:
    results = [compare_trace(_trace(), top_k=1, gold_chunk_ids=["c2"]) for _ in range(2)]
    summary = summarize(results)
    assert summary.n == 2
    assert summary.changed == 2
    assert summary.new_hit_rate == 1.0
