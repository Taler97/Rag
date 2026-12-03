from __future__ import annotations

from tracerag.eval.metrics import hit_at_k, mean, ndcg_at_k, recall_at_k, reciprocal_rank


def test_hit_and_recall() -> None:
    ranked = ["a", "b", "c"]
    relevant = {"c"}
    assert hit_at_k(ranked, relevant, 1) == 0.0
    assert hit_at_k(ranked, relevant, 3) == 1.0
    assert recall_at_k(ranked, relevant, 1) == 0.0
    assert recall_at_k(ranked, relevant, 3) == 1.0


def test_reciprocal_rank() -> None:
    assert reciprocal_rank(["a", "b", "c"], {"c"}) == 1 / 3
    assert reciprocal_rank(["a"], {"z"}) == 0.0


def test_ndcg_binary_relevance() -> None:
    assert ndcg_at_k(["a", "b"], {"a"}, 2) == 1.0
    assert ndcg_at_k(["b", "a"], {"a"}, 2) < 1.0
    assert ndcg_at_k(["b"], {"a"}, 2) == 0.0


def test_mean() -> None:
    assert mean([1.0, 0.0]) == 0.5
    assert mean([]) == 0.0
