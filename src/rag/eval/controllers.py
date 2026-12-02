"""热参数控制器：从 trace/failure 信号提出单参数变更建议。"""

from __future__ import annotations

from dataclasses import dataclass

from rag.core.config import Settings
from rag.core.contracts import TraceRecord


@dataclass(frozen=True)
class Proposal:
    param: str
    from_value: float
    to_value: float
    reason: str


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def propose_controllers(
    traces: list[TraceRecord],
    failures: list[dict[str, object]],
    settings: Settings,
) -> list[Proposal]:
    if not traces:
        return []
    n = len(traces)
    p95 = _p95([float(trace.latency_ms.get("total_ms", 0.0)) for trace in traces])
    retrieval_failures = sum(
        1
        for item in failures
        if item.get("stage") == "retrieval"
        and str(item.get("subtype", "")).startswith("gold_not")
    )
    failure_rate = retrieval_failures / n
    proposals: list[Proposal] = []
    max_latency = settings.autopilot.guardrails.p95_retrieval_ms_max
    if p95 > max_latency and settings.retrieval.rerank_top_n > 10:
        proposals.append(
            Proposal(
                "retrieval.rerank_top_n",
                float(settings.retrieval.rerank_top_n),
                float(max(10, settings.retrieval.rerank_top_n - 5)),
                f"p95 {p95:.0f}ms 超过 {max_latency}ms，先降精排深度",
            )
        )
        return proposals
    if failure_rate >= 0.05:
        if settings.retrieval.recall_k < 150:
            proposals.append(
                Proposal(
                    "retrieval.recall_k",
                    float(settings.retrieval.recall_k),
                    float(min(150, settings.retrieval.recall_k + 10)),
                    f"retrieval gold_not_* 比例 {failure_rate:.3f}，提高召回深度",
                )
            )
        if settings.retrieval.ef_search < 256:
            proposals.append(
                Proposal(
                    "retrieval.ef_search",
                    float(settings.retrieval.ef_search),
                    float(min(256, settings.retrieval.ef_search + 16)),
                    "ANN 召回失败，提高 ef_search",
                )
            )
    return proposals


__all__ = ["Proposal", "propose_controllers"]
