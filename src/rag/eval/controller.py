"""Canary 判定与自动回滚：护栏优先，其次最小样本与 answer_rate lift。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from psycopg import Connection

from rag.core.config import AutopilotConfig
from rag.core.contracts import TraceRecord
from rag.eval.experiments import update_decision
from rag.eval.guardrails import GuardrailReport, evaluate_guardrails


@dataclass(frozen=True)
class CanaryDecision:
    decision: str
    reason: str
    guardrails: GuardrailReport
    treatment_n: int
    control_n: int
    answer_lift: float | None


def decide_canary(
    traces: list[TraceRecord],
    config: AutopilotConfig,
    *,
    experiment_id: str,
) -> CanaryDecision:
    selected = [trace for trace in traces if trace.experiment_id == experiment_id]
    treatment = [trace for trace in selected if trace.arm == "treatment"]
    control = [trace for trace in selected if trace.arm == "control"]
    report = evaluate_guardrails(selected, config.guardrails, arm="treatment")
    if not report.passed:
        failed = [check.name for check in report.checks if not check.ok]
        return CanaryDecision(
            decision="rolled_back",
            reason=f"护栏越界: {', '.join(failed)}",
            guardrails=report,
            treatment_n=len(treatment),
            control_n=len(control),
            answer_lift=None,
        )
    if len(treatment) < config.min_sample_per_arm or len(control) < config.min_sample_per_arm:
        return CanaryDecision(
            decision="running",
            reason=f"样本不足 treatment={len(treatment)} control={len(control)}",
            guardrails=report,
            treatment_n=len(treatment),
            control_n=len(control),
            answer_lift=None,
        )

    def answer_rate(items: list[TraceRecord]) -> float:
        if not items:
            return 0.0
        answered = sum(1 for trace in items if trace.answer and trace.answer.strip())
        return answered / len(items)

    lift = round(answer_rate(treatment) - answer_rate(control), 4)
    return CanaryDecision(
        decision="promoted" if lift > 0 else "inconclusive",
        reason=f"answer_rate lift={lift:+.4f}",
        guardrails=report,
        treatment_n=len(treatment),
        control_n=len(control),
        answer_lift=lift,
    )


def apply_decision(
    conn: Connection[dict],
    *,
    experiment_id: str,
    result: CanaryDecision,
    rollback_version: str | None = None,
) -> None:
    metrics: dict[str, Any] = {
        "treatment_n": result.treatment_n,
        "control_n": result.control_n,
        "answer_lift": result.answer_lift,
        "guardrails": [
            {"name": check.name, "value": check.value, "threshold": check.threshold, "ok": check.ok}
            for check in result.guardrails.checks
        ],
        "reason": result.reason,
    }
    update_decision(
        conn,
        experiment_id,
        decision=result.decision,
        metrics=metrics,
        rollback_version=rollback_version if result.decision == "rolled_back" else None,
    )


__all__ = ["CanaryDecision", "apply_decision", "decide_canary"]
