"""Canary 启动前的冷却、预算与连续回滚降级检查。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class StartDecision:
    allowed: bool
    reason: str


def evaluate_start(
    *,
    rollback_times: list[datetime],
    experiment_times: list[datetime],
    now: datetime | None = None,
    cooldown_days: int = 7,
    max_changes_per_week: int = 5,
) -> StartDecision:
    now = now or datetime.now(UTC)
    recent_rollbacks = [t for t in rollback_times if now - t <= timedelta(days=30)]
    if len(recent_rollbacks) >= 2:
        return StartDecision(False, "同一参数 30 天内回滚 2 次，已冻结，转人审")
    recent_cooldown = [t for t in rollback_times if now - t <= timedelta(days=cooldown_days)]
    if recent_cooldown:
        return StartDecision(False, f"冷却期内（{cooldown_days} 天），暂不启动新实验")
    recent_experiments = [t for t in experiment_times if now - t <= timedelta(days=7)]
    if len(recent_experiments) >= max_changes_per_week:
        return StartDecision(False, "本周变更预算已用完")
    return StartDecision(True, "ok")


__all__ = ["StartDecision", "evaluate_start"]
