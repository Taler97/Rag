"""后台任务队列端口与 PostgreSQL 实现（v1）。

后续换 RabbitMQ 时只替换 JobQueue 实现；业务代码只依赖 Protocol。
at-least-once：claim 后必须 ack/fail；同一个 job 可能被重复投递，处理端要幂等。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from psycopg import Connection
from psycopg.types.json import Jsonb

MAX_LOCK_MINUTES = 30


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


class JobQueue(Protocol):
    def enqueue(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        run_after: datetime | None = None,
        max_attempts: int = 3,
    ) -> int: ...

    def claim(self, kind: str) -> Job | None: ...

    def ack(self, job_id: int) -> None: ...

    def fail(self, job_id: int, error: str) -> None: ...


class PgJobQueue:
    """基于 job_runs + SKIP LOCKED 的最小实现。

    调用方负责 commit：worker 应在一个短事务里 claim，然后提交，再执行重活。
    """

    def __init__(self, conn: Connection[dict]) -> None:
        self._conn = conn

    def enqueue(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        run_after: datetime | None = None,
        max_attempts: int = 3,
    ) -> int:
        row = self._conn.execute(
            """
            INSERT INTO rag.job_runs (kind, payload, state, attempts, max_attempts, run_after)
            VALUES (%s, %s, 'pending', 0, %s, COALESCE(%s, now()))
            RETURNING id
            """,
            (kind, Jsonb(payload), max_attempts, run_after),
        ).fetchone()
        if row is None:
            raise RuntimeError("enqueue 未返回 job id")
        return int(row["id"])

    def claim(self, kind: str) -> Job | None:
        row = self._conn.execute(
            """
            UPDATE rag.job_runs
            SET state = 'running', locked_at = now(), attempts = attempts + 1,
                updated_at = now()
            WHERE id = (
                SELECT id FROM rag.job_runs
                WHERE state = 'pending'
                  AND kind = %s
                  AND run_after <= now()
                  AND (locked_at IS NULL OR locked_at < now() - make_interval(mins => %s))
                ORDER BY created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING id, kind, payload, attempts, max_attempts
            """,
            (kind, MAX_LOCK_MINUTES),
        ).fetchone()
        if row is None:
            return None
        payload = row["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return Job(
            id=int(row["id"]),
            kind=str(row["kind"]),
            payload=dict(payload or {}),
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
        )

    def ack(self, job_id: int) -> None:
        self._conn.execute(
            """
            UPDATE rag.job_runs
            SET state = 'done', locked_at = NULL, updated_at = now()
            WHERE id = %s
            """,
            (job_id,),
        )

    def fail(self, job_id: int, error: str) -> None:
        row = self._conn.execute(
            "SELECT attempts, max_attempts FROM rag.job_runs WHERE id = %s",
            (job_id,),
        ).fetchone()
        if row is None:
            return
        attempts = int(row["attempts"])
        max_attempts = int(row["max_attempts"])
        if attempts >= max_attempts:
            self._conn.execute(
                """
                UPDATE rag.job_runs
                SET state = 'dead', error = %s, locked_at = NULL, updated_at = now()
                WHERE id = %s
                """,
                (error[:2000], job_id),
            )
            return
        delay_s = min(3600, 30 * (2 ** max(0, attempts - 1)))
        self._conn.execute(
            """
            UPDATE rag.job_runs
            SET state = 'pending', error = %s, locked_at = NULL,
                run_after = now() + make_interval(secs => %s), updated_at = now()
            WHERE id = %s
            """,
            (error[:2000], delay_s, job_id),
        )

    def stats(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT state, count(*) AS n FROM rag.job_runs GROUP BY state ORDER BY state"
        ).fetchall()
        return {str(row["state"]): int(row["n"]) for row in rows}


__all__ = ["Job", "JobQueue", "PgJobQueue"]
