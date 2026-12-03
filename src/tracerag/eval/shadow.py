"""Shadow 回放：用 trace 候选集比较当前 rerank 与替代排序。

不访问模型、不改写线上请求；输入是 request_traces 里的 candidates/context，
输出是每条 trace 的 top-k 变化和可选 gold 命中变化。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tracerag.core.contracts import TraceRecord

RrfConfig = tuple[float, float, int]


@dataclass(frozen=True)
class ShadowResult:
    request_id: str
    query: str
    old_ids: list[str]
    new_ids: list[str]
    changed: bool
    old_hit: bool | None = None
    new_hit: bool | None = None


@dataclass(frozen=True)
class ShadowSummary:
    n: int
    changed: int
    old_hit: int
    new_hit: int
    old_hit_rate: float
    new_hit_rate: float
    examples: list[ShadowResult] = field(default_factory=list)


def _chunk_id(item: dict[str, Any]) -> str | None:
    value = item.get("chunk_id")
    return str(value) if value is not None else None


def _score(item: dict[str, Any], key: str) -> float:
    value = item.get(key)
    return float(value) if value is not None else 0.0


def rrf_rank(
    candidates: list[dict[str, Any]],
    *,
    top_k: int = 8,
    dense_weight: float = 1.0,
    rerank_weight: float = 2.0,
    rrf_k: int = 60,
) -> list[str]:
    """按 dense / rerank 名次做加权 RRF，返回 top-k chunk_id。"""
    items = [item for item in candidates if _chunk_id(item)]
    if not items:
        return []
    dense = sorted(items, key=lambda item: _score(item, "vec_score"), reverse=True)
    rerank = sorted(items, key=lambda item: _score(item, "rerank_score"), reverse=True)
    scores: dict[str, float] = {}
    for rank, item in enumerate(dense, start=1):
        cid = _chunk_id(item)
        if cid is not None:
            scores[cid] = scores.get(cid, 0.0) + dense_weight / (rrf_k + rank)
    for rank, item in enumerate(rerank, start=1):
        cid = _chunk_id(item)
        if cid is not None:
            scores[cid] = scores.get(cid, 0.0) + rerank_weight / (rrf_k + rank)
    ordered = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    return [cid for cid, _ in ordered[:top_k]]


def compare_trace(
    trace: TraceRecord,
    *,
    top_k: int = 8,
    gold_chunk_ids: list[str] | None = None,
    dense_weight: float = 1.0,
    rerank_weight: float = 2.0,
    rrf_k: int = 60,
) -> ShadowResult:
    candidates = [item for item in trace.candidates if isinstance(item, dict)]
    new_ids = rrf_rank(
        candidates,
        top_k=top_k,
        dense_weight=dense_weight,
        rerank_weight=rerank_weight,
        rrf_k=rrf_k,
    )
    old_ids = [
        str(item["chunk_id"])
        for item in trace.context
        if isinstance(item, dict) and item.get("chunk_id")
    ][:top_k]
    if not old_ids:
        old_ids = [
            cid
            for cid in (
                _chunk_id(item)
                for item in sorted(
                    candidates, key=lambda item: _score(item, "rerank_score"), reverse=True
                )
            )
            if cid is not None
        ][:top_k]
    gold = set(gold_chunk_ids or [])
    old_hit = (bool(gold & set(old_ids))) if gold else None
    new_hit = (bool(gold & set(new_ids))) if gold else None
    return ShadowResult(
        request_id=str(trace.request_id),
        query=trace.query,
        old_ids=old_ids,
        new_ids=new_ids,
        changed=old_ids != new_ids,
        old_hit=old_hit,
        new_hit=new_hit,
    )


def summarize(results: list[ShadowResult], *, max_examples: int = 10) -> ShadowSummary:
    n = len(results)
    old_hits = sum(1 for result in results if result.old_hit)
    new_hits = sum(1 for result in results if result.new_hit)
    return ShadowSummary(
        n=n,
        changed=sum(1 for result in results if result.changed),
        old_hit=old_hits,
        new_hit=new_hits,
        old_hit_rate=round(old_hits / n, 4) if n else 0.0,
        new_hit_rate=round(new_hits / n, 4) if n else 0.0,
        examples=[result for result in results if result.changed][:max_examples],
    )


__all__ = ["ShadowResult", "ShadowSummary", "compare_trace", "rrf_rank", "summarize"]
