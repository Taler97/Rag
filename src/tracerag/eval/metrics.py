"""检索指标：hit@k、recall@k、nDCG@k、MRR。

只实现评测所需的最小集合，且**不引入评测框架**：ranx / pytrec_eval 会拖进
numpy/pandas，而这里的输入是几千条 query 的字典列表，49 行足够。
另有一个实务原因：换实现会改变既有 bench/reports 的可比性，而
CONTRIBUTING 要求"改动前后同一数据集的关键指标对比"。
"""

from __future__ import annotations

import math
from collections.abc import Sequence


def hit_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    if k <= 0:
        raise ValueError("k 必须为正数")
    return 1.0 if any(item in relevant for item in ranked[:k]) else 0.0


def recall_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    found = sum(1 for item in ranked[:k] if item in relevant)
    return found / len(relevant)


def ndcg_at_k(ranked: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    dcg = sum(
        1.0 / math.log2(i + 2)
        for i, item in enumerate(ranked[:k])
        if item in relevant
    )
    ideal = sum(1.0 / math.log2(i + 2) for i in range(min(len(relevant), k)))
    return dcg / ideal if ideal else 0.0


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> float:
    for i, item in enumerate(ranked, start=1):
        if item in relevant:
            return 1.0 / i
    return 0.0


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


__all__ = ["hit_at_k", "mean", "ndcg_at_k", "recall_at_k", "reciprocal_rank"]
