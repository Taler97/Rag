from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tracerag.eval.cooldown import evaluate_start

NOW = datetime(2026, 12, 3, tzinfo=UTC)


def test_cooldown_blocks_after_recent_rollback() -> None:
    result = evaluate_start(
        rollback_times=[NOW - timedelta(days=1)],
        experiment_times=[],
        now=NOW,
    )
    assert result.allowed is False
    assert "冷却期" in result.reason


def test_two_rollbacks_in_30_days_freeze() -> None:
    result = evaluate_start(
        rollback_times=[NOW - timedelta(days=20), NOW - timedelta(days=10)],
        experiment_times=[],
        now=NOW,
    )
    assert result.allowed is False
    assert "冻结" in result.reason


def test_weekly_budget() -> None:
    result = evaluate_start(
        rollback_times=[],
        experiment_times=[NOW - timedelta(days=i) for i in range(5)],
        now=NOW,
        max_changes_per_week=5,
    )
    assert result.allowed is False
    assert "预算" in result.reason


def test_allows_when_clear() -> None:
    result = evaluate_start(
        rollback_times=[NOW - timedelta(days=10)],
        experiment_times=[],
        now=NOW,
    )
    assert result.allowed is True
