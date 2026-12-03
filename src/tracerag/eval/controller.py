"""Canary 判定与自动回滚：护栏优先，其次最小样本与 answer_rate lift。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from psycopg import Connection

from tracerag.core.config import AutopilotConfig
from tracerag.core.contracts import TraceRecord
from tracerag.eval.experiments import update_decision
from tracerag.eval.guardrails import GuardrailReport, evaluate_guardrails
from tracerag.eval.significance import two_proportion_p_value


@dataclass(frozen=True)
class CanaryDecision:
    decision: str
    reason: str
    guardrails: GuardrailReport
    treatment_n: int
    control_n: int
    answer_lift: float | None
    p_value: float | None = None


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

    treatment_success = sum(1 for trace in treatment if trace.answer and trace.answer.strip())
    control_success = sum(1 for trace in control if trace.answer and trace.answer.strip())
    lift = round(treatment_success / len(treatment) - control_success / len(control), 4)
    p_value = two_proportion_p_value(
        treatment_success, len(treatment), control_success, len(control)
    )
    significant = p_value is not None and p_value <= config.significance_alpha
    return CanaryDecision(
        decision="promoted" if lift > 0 and significant else "inconclusive",
        reason=f"answer_rate lift={lift:+.4f} p={p_value}",
        guardrails=report,
        treatment_n=len(treatment),
        control_n=len(control),
        answer_lift=lift,
        p_value=p_value,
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
        "p_value": result.p_value,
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
