from __future__ import annotations

from uuid import uuid4

from tracerag.core.config import AutopilotConfig, GuardrailConfig
from tracerag.core.contracts import TraceRecord
from tracerag.eval.controller import decide_canary
from tracerag.eval.guardrails import evaluate_guardrails


def _trace(*, arm: str, answer: str = "答案", latency: float = 100.0) -> TraceRecord:
    return TraceRecord(
        request_id=uuid4(),
        query="q",
        config_version="c1",
        index_version="i1",
        arm=arm,
        experiment_id="exp-1",
        answer=answer,
        latency_ms={"total_ms": latency},
        cost_cny=0.01,
    )


def test_guardrails_pass_and_fail_answer_rate() -> None:
    traces = [_trace(arm="treatment") for _ in range(4)]
    passed = evaluate_guardrails(traces, GuardrailConfig())
    assert passed.passed is True
    assert passed.n == 4

    rejected = [
        _trace(arm="treatment", answer="根据当前资料无法回答这个问题。")
        for _ in range(4)
    ]
    failed = evaluate_guardrails(rejected, GuardrailConfig())
    assert failed.passed is False
    assert any(check.name == "answer_rate" and not check.ok for check in failed.checks)


def test_canary_rolls_back_on_guardrail() -> None:
    traces = [_trace(arm="treatment", latency=5000.0) for _ in range(2)]
    config = AutopilotConfig(min_sample_per_arm=1)
    decision = decide_canary(traces, config, experiment_id="exp-1")
    assert decision.decision == "rolled_back"
    assert "p95_retrieval_ms" in decision.reason


def test_canary_waits_for_sample_then_promotes() -> None:
    config = AutopilotConfig(min_sample_per_arm=2, significance_alpha=1.0)
    one = decide_canary([_trace(arm="treatment")], config, experiment_id="exp-1")
    assert one.decision == "running"

    traces = [
        _trace(arm="treatment"),
        _trace(arm="treatment"),
        _trace(arm="control", answer=""),
        _trace(arm="control", answer=""),
    ]
    promoted = decide_canary(traces, config, experiment_id="exp-1")
    assert promoted.decision == "promoted"
    assert promoted.answer_lift == 1.0
