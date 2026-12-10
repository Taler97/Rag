from __future__ import annotations

import os
import threading
from datetime import UTC, date, datetime
from uuid import uuid4

import pytest

from tracerag.demosite.quota import (
    PostgresUsageStore,
    QuotaPolicy,
    QuotaService,
    next_reset_at,
    today_cn,
)

DSN = os.environ.get("TRACERAG_TEST_DSN")

NOW = datetime(2026, 12, 9, 2, 0, tzinfo=UTC)  # 北京时间 2026-12-09 10:00


class FakeStore:
    """内存版 UsageStore：并发安全，用于验证服务层语义。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.asks: dict[tuple[str, date], int] = {}
        self.docs: dict[tuple[str, date], int] = {}
        self.costs: dict[date, float] = {}
        self.records: list[dict[str, object]] = []

    def try_reserve(self, user_id: str, day: date, limit: int) -> int | None:
        with self._lock:
            key = (user_id, day)
            used = self.asks.get(key, 0)
            if used >= limit:
                return None
            self.asks[key] = used + 1
            return used + 1

    def release(self, user_id: str, day: date) -> None:
        with self._lock:
            key = (user_id, day)
            self.asks[key] = max(self.asks.get(key, 0) - 1, 0)

    def increment(self, user_id: str, day: date) -> int:
        with self._lock:
            key = (user_id, day)
            self.asks[key] = self.asks.get(key, 0) + 1
            return self.asks[key]

    def day_asks(self, user_id: str, day: date) -> int:
        with self._lock:
            return self.asks.get((user_id, day), 0)

    def try_reserve_docs(self, user_id: str, day: date, limit: int) -> int | None:
        with self._lock:
            key = (user_id, day)
            used = self.docs.get(key, 0)
            if used >= limit:
                return None
            self.docs[key] = used + 1
            return used + 1

    def release_docs(self, user_id: str, day: date) -> None:
        with self._lock:
            key = (user_id, day)
            self.docs[key] = max(self.docs.get(key, 0) - 1, 0)

    def day_docs(self, user_id: str, day: date) -> int:
        with self._lock:
            return self.docs.get((user_id, day), 0)

    def day_cost(self, day: date) -> float:
        with self._lock:
            return self.costs.get(day, 0.0)

    def add_cost(self, user_id: str, day: date, cost_cny: float) -> None:
        with self._lock:
            self.costs[day] = self.costs.get(day, 0.0) + cost_cny

    def record_ask(
        self,
        *,
        user_id: str,
        request_id: str | None,
        query: str,
        verdict: str | None,
        cost_cny: float,
        latency_ms: int | None,
        payload: dict[str, object] | None = None,
        doc_ids: list[str] | None = None,
    ) -> None:
        with self._lock:
            self.records.append(
                {
                    "user_id": user_id,
                    "request_id": request_id,
                    "query": query,
                    "verdict": verdict,
                    "cost_cny": cost_cny,
                    "latency_ms": latency_ms,
                    "payload": payload,
                    "doc_ids": doc_ids,
                }
            )

    def recent_asks(self, user_id: str, limit: int = 10) -> list[dict[str, object]]:
        with self._lock:
            mine = [r for r in self.records if r["user_id"] == user_id]
        return list(reversed(mine))[:limit]


def _service(store: FakeStore, *, asks: int = 3, budget: float = 10.0) -> QuotaService:
    return QuotaService(
        store,
        QuotaPolicy(daily_asks=asks, daily_budget_cny=budget),
        now=lambda: NOW,
    )


def test_day_rolls_at_beijing_midnight() -> None:
    assert today_cn(datetime(2026, 12, 8, 15, 59, tzinfo=UTC)) == date(2026, 12, 8)
    assert today_cn(datetime(2026, 12, 8, 16, 0, tzinfo=UTC)) == date(2026, 12, 9)
    assert next_reset_at(NOW) == datetime(2026, 12, 10, 0, 0, tzinfo=next_reset_at(NOW).tzinfo)


def test_reserve_allows_up_to_limit_then_blocks() -> None:
    store = FakeStore()
    service = _service(store, asks=3)
    decisions = [service.reserve("u1") for _ in range(4)]
    assert [d.ok for d in decisions] == [True, True, True, False]
    assert [d.used for d in decisions[:3]] == [1, 2, 3]
    assert decisions[3].reason == "quota_exhausted"
    assert decisions[3].remaining == 0
    assert store.day_asks("u1", today_cn(NOW)) == 3


def test_quota_is_per_user() -> None:
    store = FakeStore()
    service = _service(store, asks=1)
    assert service.reserve("u1").ok is True
    assert service.reserve("u2").ok is True
    assert service.reserve("u1").ok is False


def test_budget_exhausted_blocks_even_with_quota_left() -> None:
    store = FakeStore()
    store.costs[today_cn(NOW)] = 10.0
    service = _service(store, asks=10, budget=10.0)
    decision = service.reserve("u1")
    assert decision.ok is False
    assert decision.reason == "budget_exhausted"
    assert store.day_asks("u1", today_cn(NOW)) == 0


def test_cancel_returns_the_reserved_slot() -> None:
    store = FakeStore()
    service = _service(store, asks=1)
    assert service.reserve("u1").ok is True
    service.cancel("u1")
    assert service.reserve("u1").ok is True


def test_unlimited_account_bypasses_daily_limit() -> None:
    store = FakeStore()
    service = _service(store, asks=1)
    assert service.reserve("internal").ok is True
    assert service.reserve("internal").ok is False
    for _ in range(5):
        decision = service.reserve("internal", unlimited=True)
        assert decision.ok is True
        assert decision.unlimited is True
    assert service.status("internal", unlimited=True).unlimited is True
    assert store.day_asks("internal", today_cn(NOW)) == 6


def test_unlimited_account_still_respects_global_budget() -> None:
    store = FakeStore()
    store.costs[today_cn(NOW)] = 10.0
    service = _service(store, asks=10, budget=10.0)
    decision = service.reserve("internal", unlimited=True)
    assert decision.ok is False
    assert decision.reason == "budget_exhausted"


def test_settle_records_cost_and_detail() -> None:
    store = FakeStore()
    service = _service(store, asks=5)
    service.reserve("u1")
    service.settle(
        "u1",
        request_id="r1",
        query="储能配置规模",
        verdict="full",
        cost_cny=0.0123,
        latency_ms=1800,
        payload={"answer": "桩答案", "scope_label": "1 份文档"},
        doc_ids=["doc_a"],
    )
    assert store.records[0]["query"] == "储能配置规模"
    assert store.records[0]["payload"] == {"answer": "桩答案", "scope_label": "1 份文档"}
    assert store.records[0]["doc_ids"] == ["doc_a"]
    assert store.day_cost(today_cn(NOW)) == pytest.approx(0.0123)
    status = service.status("u1")
    assert status.used == 1
    assert status.remaining == 4


def test_zero_cost_ask_does_not_touch_budget() -> None:
    store = FakeStore()
    service = _service(store, asks=5)
    service.settle("u1", request_id=None, query="q", verdict=None, cost_cny=0.0, latency_ms=None)
    assert store.day_cost(today_cn(NOW)) == 0.0


def test_concurrent_reserve_never_exceeds_limit() -> None:
    store = FakeStore()
    service = _service(store, asks=10)
    results: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        decision = service.reserve("u1")
        with lock:
            results.append(decision.ok)

    threads = [threading.Thread(target=worker) for _ in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(results) == 10
    assert store.day_asks("u1", today_cn(NOW)) == 10


@pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")
def test_postgres_reserve_is_atomic() -> None:
    from tracerag.store.migrate import migrate

    assert DSN
    migrate(DSN)
    store = PostgresUsageStore(DSN)
    user_id = str(uuid4())
    successes: list[bool] = []
    lock = threading.Lock()

    def worker() -> None:
        got = store.try_reserve(user_id, date(2026, 12, 9), 10)
        with lock:
            successes.append(got is not None)

    threads = [threading.Thread(target=worker) for _ in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(successes) == 10
    assert store.day_asks(user_id, date(2026, 12, 9)) == 10
