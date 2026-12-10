"""demo 站的账号配额与全局日预算。

规则：

- 每个账号每天最多 ``daily_asks`` 次提问，按北京时间（UTC+8）切日；
- 全站每天最多花 ``daily_budget_cny``，用完进入只读模式；
- 预占（reserve）必须发生在调用上游模型之前，超限时不得产生任何模型调用。

本模块不依赖 FastAPI、不依赖 ``demo/`` 前端，便于单测。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from tracerag.core.config import get_settings
from tracerag.store.db import connect

CN = timezone(timedelta(hours=8))


@lru_cache(maxsize=16)
def resolve_zone(name: str) -> ZoneInfo:
    """IANA 时区名 → ZoneInfo；未知名字给出可操作的报错。"""
    try:
        return ZoneInfo(name)
    except Exception as exc:  # noqa: BLE001 - Windows 缺 tzdata 时也走这里
        raise ValueError(
            f"未知时区 {name!r}；请用 IANA 名（如 Asia/Shanghai / UTC），"
            "Windows 上需要安装 tzdata"
        ) from exc


def today_in(tz: str = "Asia/Shanghai", now: datetime | None = None) -> date:
    """指定时区下的日期。"""
    return (now or datetime.now(UTC)).astimezone(resolve_zone(tz)).date()


def next_reset_in(tz: str = "Asia/Shanghai", now: datetime | None = None) -> datetime:
    """下一次额度重置时刻（指定时区的次日零点）。"""
    zone = resolve_zone(tz)
    local = (now or datetime.now(UTC)).astimezone(zone)
    return datetime.combine(local.date() + timedelta(days=1), time.min, zone)


def today_cn(now: datetime | None = None) -> date:
    """兼容旧调用：北京时间下的今天。新代码用 ``today_in``。"""
    return today_in("Asia/Shanghai", now)


def next_reset_at(now: datetime | None = None) -> datetime:
    """兼容旧调用：北京时间次日零点。新代码用 ``next_reset_in``。"""
    return next_reset_in("Asia/Shanghai", now)


@dataclass(frozen=True)
class QuotaPolicy:
    daily_asks: int = 10
    daily_budget_cny: float = 50.0
    #: 每人每天可入库的文档数（上传 demo）。
    daily_docs: int = 2


@dataclass(frozen=True)
class QuotaDecision:
    """一次额度判定。``ok=False`` 时调用方必须直接拒绝，不得访问上游。"""

    ok: bool
    used: int
    limit: int
    reason: str | None = None  # None / "quota_exhausted" / "budget_exhausted"
    reset_at: datetime | None = None
    spent_cny: float = 0.0
    #: 内部账号：不受每日次数限制（全局预算仍然生效）。
    unlimited: bool = False
    #: 当日已入库文档数 / 上限（上传 demo 用）。
    docs_used: int = 0
    docs_limit: int = 0

    @property
    def remaining(self) -> int:
        return max(self.limit - self.used, 0)

    @property
    def docs_remaining(self) -> int:
        return max(self.docs_limit - self.docs_used, 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "used": self.used,
            "limit": self.limit,
            "remaining": self.remaining,
            "reason": self.reason,
            "reset_at": self.reset_at.isoformat() if self.reset_at else None,
            "spent_cny": round(self.spent_cny, 6),
            "unlimited": self.unlimited,
            "docs_used": self.docs_used,
            "docs_limit": self.docs_limit,
            "docs_remaining": self.docs_remaining,
        }


class UsageStore(Protocol):
    """配额存储。PostgreSQL 实现见 :class:`PostgresUsageStore`。"""

    def try_reserve(self, user_id: str, day: date, limit: int) -> int | None: ...

    def increment(self, user_id: str, day: date) -> int: ...

    def release(self, user_id: str, day: date) -> None: ...

    def day_asks(self, user_id: str, day: date) -> int: ...

    def try_reserve_docs(self, user_id: str, day: date, limit: int) -> int | None: ...

    def release_docs(self, user_id: str, day: date) -> None: ...

    def day_docs(self, user_id: str, day: date) -> int: ...

    def day_cost(self, day: date) -> float: ...

    def add_cost(self, user_id: str, day: date, cost_cny: float) -> None: ...

    def record_ask(
        self,
        *,
        user_id: str,
        request_id: str | None,
        query: str,
        verdict: str | None,
        cost_cny: float,
        latency_ms: int | None,
        payload: dict[str, Any] | None = None,
        doc_ids: list[str] | None = None,
    ) -> None: ...

    def recent_asks(self, user_id: str, limit: int = 10) -> list[dict[str, Any]]: ...


class QuotaService:
    """在存储之上做“预算 → 原子预占 → 结算/回滚”的编排。"""

    def __init__(
        self,
        store: UsageStore,
        policy: QuotaPolicy | None = None,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        timezone: str | None = None,
    ) -> None:
        self._store = store
        self.policy = policy or QuotaPolicy()
        self._now = now
        self._tz = timezone or get_settings().app.timezone

    def status(self, user_id: str, *, unlimited: bool = False) -> QuotaDecision:
        now = self._now()
        day = today_in(self._tz, now)
        return QuotaDecision(
            ok=True,
            used=self._store.day_asks(user_id, day),
            limit=self.policy.daily_asks,
            reset_at=next_reset_in(self._tz, now),
            spent_cny=self._store.day_cost(day),
            unlimited=unlimited,
            docs_used=self._store.day_docs(user_id, day),
            docs_limit=self.policy.daily_docs,
        )

    def reserve(self, user_id: str, *, unlimited: bool = False) -> QuotaDecision:
        """先占一个名额；返回 ``ok=False`` 表示已被限流。"""
        now = self._now()
        day = today_in(self._tz, now)
        spent = self._store.day_cost(day)
        if spent >= self.policy.daily_budget_cny:
            return QuotaDecision(
                ok=False,
                used=self._store.day_asks(user_id, day),
                limit=self.policy.daily_asks,
                reason="budget_exhausted",
                reset_at=next_reset_in(self._tz, now),
                spent_cny=spent,
            )
        if unlimited:
            counted = self._store.increment(user_id, day)
            return QuotaDecision(
                ok=True,
                used=counted,
                limit=self.policy.daily_asks,
                reset_at=next_reset_in(self._tz, now),
                spent_cny=spent,
                unlimited=True,
            )
        used = self._store.try_reserve(user_id, day, self.policy.daily_asks)
        if used is None:
            return QuotaDecision(
                ok=False,
                used=self._store.day_asks(user_id, day),
                limit=self.policy.daily_asks,
                reason="quota_exhausted",
                reset_at=next_reset_in(self._tz, now),
                spent_cny=spent,
            )
        return QuotaDecision(
            ok=True,
            used=used,
            limit=self.policy.daily_asks,
            reset_at=next_reset_in(self._tz, now),
            spent_cny=spent,
        )

    def settle(
        self,
        user_id: str,
        *,
        request_id: str | None,
        query: str,
        verdict: str | None,
        cost_cny: float,
        latency_ms: int | None,
        payload: dict[str, Any] | None = None,
        doc_ids: list[str] | None = None,
    ) -> None:
        """上游成功后记账：写明细、累加当日成本。"""
        day = today_in(self._tz, self._now())
        self._store.record_ask(
            user_id=user_id,
            request_id=request_id,
            query=query,
            verdict=verdict,
            cost_cny=cost_cny,
            latency_ms=latency_ms,
            payload=payload,
            doc_ids=doc_ids,
        )
        if cost_cny > 0:
            self._store.add_cost(user_id, day, cost_cny)

    def cancel(self, user_id: str) -> None:
        """上游失败时把占用的名额还回去，避免“没答上还扣一次”。"""
        self._store.release(user_id, today_in(self._tz, self._now()))

    def recent_asks(self, user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        return self._store.recent_asks(user_id, limit)

    def document_status(self, user_id: str, *, unlimited: bool = False) -> QuotaDecision:
        now = self._now()
        day = today_in(self._tz, now)
        used = self._store.day_docs(user_id, day)
        return QuotaDecision(
            ok=unlimited or used < self.policy.daily_docs,
            used=self._store.day_asks(user_id, day),
            limit=self.policy.daily_asks,
            reset_at=next_reset_in(self._tz, now),
            unlimited=unlimited,
            docs_used=used,
            docs_limit=self.policy.daily_docs,
        )

    def reserve_document(self, user_id: str, *, unlimited: bool = False) -> QuotaDecision:
        """占用一个"今天可入库文档"名额；返回 ``ok=False`` 时不得再解析/向量化。"""
        now = self._now()
        day = today_in(self._tz, now)
        used = self._store.day_docs(user_id, day)
        if unlimited:
            return QuotaDecision(
                ok=True,
                used=self._store.day_asks(user_id, day),
                limit=self.policy.daily_asks,
                reset_at=next_reset_in(self._tz, now),
                unlimited=True,
                docs_used=used,
                docs_limit=self.policy.daily_docs,
            )
        reserved = self._store.try_reserve_docs(user_id, day, self.policy.daily_docs)
        if reserved is None:
            return QuotaDecision(
                ok=False,
                used=self._store.day_asks(user_id, day),
                limit=self.policy.daily_asks,
                reason="docs_exhausted",
                reset_at=next_reset_in(self._tz, now),
                docs_used=used,
                docs_limit=self.policy.daily_docs,
            )
        return QuotaDecision(
            ok=True,
            used=self._store.day_asks(user_id, day),
            limit=self.policy.daily_asks,
            reset_at=next_reset_in(self._tz, now),
            docs_used=reserved,
            docs_limit=self.policy.daily_docs,
        )

    def cancel_document(self, user_id: str) -> None:
        """解析/入库失败时把当天的文档名额还回去。"""
        self._store.release_docs(user_id, today_in(self._tz, self._now()))


class PostgresUsageStore:
    """``rag.demo_usage_daily`` / ``rag.demo_asks`` 的读写实现。

    依赖迁移 ``0007_demo_quota.sql``。
    """

    def __init__(self, dsn: str) -> None:
        if not dsn:
            raise ValueError("demo 配额需要 DEMO_DB_DSN")
        self._dsn = dsn

    def try_reserve(self, user_id: str, day: date, limit: int) -> int | None:
        # 单条 UPSERT 完成“检查 + 自增”，并发下不会超发。
        with connect(self._dsn) as conn:
            row = conn.execute(
                """
                INSERT INTO rag.demo_usage_daily (user_id, day, asks)
                VALUES (%s, %s, 1)
                ON CONFLICT (user_id, day) DO UPDATE
                   SET asks = rag.demo_usage_daily.asks + 1,
                       updated_at = now()
                 WHERE rag.demo_usage_daily.asks < %s
                RETURNING asks
                """,
                (user_id, day, limit),
            ).fetchone()
        return int(row["asks"]) if row else None

    def release(self, user_id: str, day: date) -> None:
        with connect(self._dsn) as conn:
            conn.execute(
                """
                UPDATE rag.demo_usage_daily
                   SET asks = asks - 1, updated_at = now()
                 WHERE user_id = %s AND day = %s AND asks > 0
                """,
                (user_id, day),
            )

    def increment(self, user_id: str, day: date) -> int:
        """内部账号用：只计数，不设上限。"""
        with connect(self._dsn) as conn:
            row = conn.execute(
                """
                INSERT INTO rag.demo_usage_daily (user_id, day, asks)
                VALUES (%s, %s, 1)
                ON CONFLICT (user_id, day) DO UPDATE
                   SET asks = rag.demo_usage_daily.asks + 1,
                       updated_at = now()
                RETURNING asks
                """,
                (user_id, day),
            ).fetchone()
        return int(row["asks"]) if row else 1

    def day_asks(self, user_id: str, day: date) -> int:
        with connect(self._dsn) as conn:
            row = conn.execute(
                "SELECT asks FROM rag.demo_usage_daily WHERE user_id = %s AND day = %s",
                (user_id, day),
            ).fetchone()
        return int(row["asks"]) if row else 0

    def day_cost(self, day: date) -> float:
        with connect(self._dsn) as conn:
            row = conn.execute(
                "SELECT coalesce(sum(cost_cny), 0) AS total"
                "  FROM rag.demo_usage_daily WHERE day = %s",
                (day,),
            ).fetchone()
        return float(row["total"]) if row else 0.0

    def try_reserve_docs(self, user_id: str, day: date, limit: int) -> int | None:
        with connect(self._dsn) as conn:
            row = conn.execute(
                """
                INSERT INTO rag.demo_usage_daily (user_id, day, docs)
                VALUES (%s, %s, 1)
                ON CONFLICT (user_id, day) DO UPDATE
                   SET docs = rag.demo_usage_daily.docs + 1,
                       updated_at = now()
                 WHERE rag.demo_usage_daily.docs < %s
                RETURNING docs
                """,
                (user_id, day, limit),
            ).fetchone()
        return int(row["docs"]) if row else None

    def release_docs(self, user_id: str, day: date) -> None:
        with connect(self._dsn) as conn:
            conn.execute(
                """
                UPDATE rag.demo_usage_daily
                   SET docs = greatest(docs - 1, 0), updated_at = now()
                 WHERE user_id = %s AND day = %s
                """,
                (user_id, day),
            )

    def day_docs(self, user_id: str, day: date) -> int:
        with connect(self._dsn) as conn:
            row = conn.execute(
                "SELECT docs FROM rag.demo_usage_daily WHERE user_id = %s AND day = %s",
                (user_id, day),
            ).fetchone()
        return int(row["docs"]) if row else 0

    def add_cost(self, user_id: str, day: date, cost_cny: float) -> None:
        with connect(self._dsn) as conn:
            conn.execute(
                """
                INSERT INTO rag.demo_usage_daily (user_id, day, asks, cost_cny)
                VALUES (%s, %s, 0, %s)
                ON CONFLICT (user_id, day) DO UPDATE
                   SET cost_cny = rag.demo_usage_daily.cost_cny + EXCLUDED.cost_cny,
                       updated_at = now()
                """,
                (user_id, day, cost_cny),
            )

    def record_ask(
        self,
        *,
        user_id: str,
        request_id: str | None,
        query: str,
        verdict: str | None,
        cost_cny: float,
        latency_ms: int | None,
        payload: dict[str, Any] | None = None,
        doc_ids: list[str] | None = None,
    ) -> None:
        with connect(self._dsn) as conn:
            conn.execute(
                """
                INSERT INTO rag.demo_asks
                    (user_id, request_id, query, verdict, cost_cny, latency_ms, payload, doc_ids)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    user_id,
                    request_id,
                    query,
                    verdict,
                    cost_cny,
                    latency_ms,
                    Jsonb(payload) if payload is not None else None,
                    Jsonb(doc_ids) if doc_ids is not None else None,
                ),
            )

    def recent_asks(self, user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        with connect(self._dsn) as conn:
            rows = conn.execute(
                """
                SELECT id, request_id, query, verdict, cost_cny, latency_ms,
                       created_at, payload, doc_ids
                  FROM rag.demo_asks
                 WHERE user_id = %s
                 ORDER BY id DESC
                 LIMIT %s
                """,
                (user_id, limit),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "request_id": str(row["request_id"]) if row["request_id"] else None,
                "query": row["query"],
                "verdict": row["verdict"],
                "cost_cny": float(row["cost_cny"] or 0),
                "latency_ms": row["latency_ms"],
                "created_at": row["created_at"].isoformat(),
                "payload": row["payload"],
                "doc_ids": row["doc_ids"],
            }
            for row in rows
        ]
