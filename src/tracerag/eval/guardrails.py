"""护栏评估：只用 trace 可计算的指标，缺数据的规则明确跳过。"""

from __future__ import annotations

from dataclasses import dataclass, field

from tracerag.core.config import GuardrailConfig
from tracerag.core.contracts import TraceRecord


@dataclass(frozen=True)
class GuardrailCheck:
    name: str
    value: float
    threshold: float
    ok: bool
    unit: str = ""


@dataclass(frozen=True)
class GuardrailReport:
    passed: bool
    n: int
    checks: list[GuardrailCheck] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
    return ordered[index]


def evaluate_guardrails(
    traces: list[TraceRecord],
    config: GuardrailConfig,
    *,
    arm: str = "treatment",
) -> GuardrailReport:
    selected = [trace for trace in traces if trace.arm == arm]
    n = len(selected)
    if n == 0:
        return GuardrailReport(passed=True, n=0, skipped=["no samples"])

    latencies = [
        float(trace.latency_ms.get("total_ms", 0.0))
        for trace in selected
        if trace.latency_ms.get("total_ms") is not None
    ]
    costs = [trace.cost_cny for trace in selected]
    answered = [
        trace
        for trace in selected
        if trace.answer
        and trace.answer.strip()
        and not trace.answer.startswith("根据当前资料无法回答")
    ]
    checks = [
        GuardrailCheck(
            name="p95_retrieval_ms",
            value=round(_p95(latencies), 2),
            threshold=float(config.p95_retrieval_ms_max),
            ok=_p95(latencies) <= config.p95_retrieval_ms_max,
            unit="ms",
        ),
        GuardrailCheck(
            name="cost_per_query_cny",
            value=round(sum(costs) / n, 6),
            threshold=config.cost_per_query_max_cny,
            ok=(sum(costs) / n) <= config.cost_per_query_max_cny,
            unit="CNY",
        ),
        GuardrailCheck(
            name="answer_rate",
            value=round(len(answered) / n, 4),
            threshold=config.answer_rate_min,
            ok=(len(answered) / n) >= config.answer_rate_min,
        ),
    ]
    return GuardrailReport(
        passed=all(check.ok for check in checks),
        n=n,
        checks=checks,
        skipped=["ood_leak_rate", "faithfulness", "error_rate"],
    )


__all__ = ["GuardrailCheck", "GuardrailReport", "evaluate_guardrails"]
