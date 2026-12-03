"""L1 检索评测 runner。

search_fn 由调用方注入：M1 接真实检索，M0 用假函数跑通指标与报告。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from tracerag.eval.datasets import EvalQuery, Qrel, group_qrels
from tracerag.eval.metrics import (
    hit_at_k,
    mean,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
)

SearchFn = Callable[[EvalQuery], Sequence[str]]


@dataclass(frozen=True)
class EvalRunResult:
    n: int
    metrics: dict[str, float]
    per_query: list[dict[str, float | str]] = field(default_factory=list)


def run_retrieval_eval(
    queries: Sequence[EvalQuery],
    qrels: Sequence[Qrel],
    search_fn: SearchFn,
    *,
    k_values: Sequence[int] = (1, 5, 10),
) -> EvalRunResult:
    grouped = group_qrels(list(qrels))
    per_query: list[dict[str, float | str]] = []

    buckets: dict[str, list[float]] = {}
    for k in k_values:
        buckets[f"hit@{k}"] = []
        buckets[f"recall@{k}"] = []
        buckets[f"ndcg@{k}"] = []
    buckets["mrr"] = []

    for query in queries:
        relevant = grouped.get(query.id, set())
        if not relevant:
            continue
        ranked = list(search_fn(query))
        row: dict[str, float | str] = {"query_id": query.id}
        for k in k_values:
            h = hit_at_k(ranked, relevant, k)
            r = recall_at_k(ranked, relevant, k)
            n = ndcg_at_k(ranked, relevant, k)
            buckets[f"hit@{k}"].append(h)
            buckets[f"recall@{k}"].append(r)
            buckets[f"ndcg@{k}"].append(n)
            row[f"hit@{k}"] = h
            row[f"recall@{k}"] = r
            row[f"ndcg@{k}"] = n
        rr = reciprocal_rank(ranked, relevant)
        buckets["mrr"].append(rr)
        row["mrr"] = rr
        per_query.append(row)

    metrics = {name: mean(values) for name, values in buckets.items()}
    return EvalRunResult(n=len(per_query), metrics=metrics, per_query=per_query)


__all__ = ["EvalRunResult", "SearchFn", "run_retrieval_eval"]
