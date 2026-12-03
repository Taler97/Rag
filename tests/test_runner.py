from __future__ import annotations

from tracerag.eval.datasets import EvalQuery, Qrel
from tracerag.eval.runner import run_retrieval_eval


def test_retrieval_eval_metrics() -> None:
    queries = [
        EvalQuery(id="q1", query="a"),
        EvalQuery(id="q2", query="b"),
    ]
    qrels = [
        Qrel(query_id="q1", doc_content_hash="d1"),
        Qrel(query_id="q2", doc_content_hash="d2"),
    ]

    def search(query: EvalQuery) -> list[str]:
        return {"q1": ["x", "d1"], "q2": ["d2"]}[query.id]

    result = run_retrieval_eval(queries, qrels, search, k_values=(1, 5))
    assert result.n == 2
    assert result.metrics["hit@1"] == 0.5
    assert result.metrics["hit@5"] == 1.0
    assert result.metrics["recall@5"] == 1.0
    assert result.metrics["mrr"] == (0.5 + 1.0) / 2
