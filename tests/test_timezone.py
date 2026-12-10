"""时区配置：配额日切与重置时刻。"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from tracerag.demosite.quota import (
    QuotaPolicy,
    QuotaService,
    next_reset_in,
    resolve_zone,
    today_in,
)

# UTC 2026-12-10 17:00 == 北京时间 2026-12-11 01:00
NOW = datetime(2026, 12, 10, 17, 0, tzinfo=UTC)


class _Store:
    def __init__(self) -> None:
        self.asks: dict[tuple[str, date], int] = {}

    def try_reserve(self, user_id: str, day: date, limit: int) -> int | None:
        used = self.asks.get((user_id, day), 0) + 1
        if used > limit:
            return None
        self.asks[(user_id, day)] = used
        return used

    def increment(self, user_id: str, day: date) -> int:
        self.asks[(user_id, day)] = self.asks.get((user_id, day), 0) + 1
        return self.asks[(user_id, day)]

    def release(self, user_id: str, day: date) -> None:
        if self.asks.get((user_id, day), 0) > 0:
            self.asks[(user_id, day)] -= 1

    def day_asks(self, user_id: str, day: date) -> int:
        return self.asks.get((user_id, day), 0)

    def try_reserve_docs(self, user_id: str, day: date, limit: int) -> int | None:
        return self.try_reserve(user_id, day, limit)

    def release_docs(self, user_id: str, day: date) -> None:
        self.release(user_id, day)

    def day_docs(self, user_id: str, day: date) -> int:
        return 0

    def day_cost(self, day: date) -> float:
        return 0.0

    def add_cost(self, user_id: str, day: date, cost_cny: float) -> None:
        return None

    def record_ask(self, **_: Any) -> None:
        return None

    def recent_asks(self, user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        return []


def test_today_in_uses_zone() -> None:
    assert today_in("UTC", NOW) == date(2026, 12, 10)
    assert today_in("Asia/Shanghai", NOW) == date(2026, 12, 11)


def test_next_reset_uses_zone() -> None:
    reset_utc = next_reset_in("UTC", NOW)
    assert reset_utc.utcoffset() is not None
    assert reset_utc.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert reset_utc.date() == date(2026, 12, 11)

    reset_cn = next_reset_in("Asia/Shanghai", NOW)
    assert reset_cn.utcoffset() is not None
    assert reset_cn.utcoffset().total_seconds() == 8 * 3600  # type: ignore[union-attr]
    assert reset_cn.date() == date(2026, 12, 12)


def test_unknown_zone_is_rejected() -> None:
    with pytest.raises(ValueError, match="IANA"):
        resolve_zone("Nowhere/Nope")


def test_quota_service_uses_configured_timezone() -> None:
    store = _Store()
    service = QuotaService(
        store,
        QuotaPolicy(daily_asks=2),
        now=lambda: NOW,
        timezone="UTC",
    )

    decision = service.reserve("u1")
    assert decision.ok
    assert service.reserve("u1").ok
    third = service.reserve("u1")
    assert third.ok is False
    assert third.reset_at is not None
    assert third.reset_at.date() == date(2026, 12, 11)  # UTC 次日零点
    assert third.reset_at.utcoffset() is not None
    assert third.reset_at.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
