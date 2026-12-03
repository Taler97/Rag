"""抽样与日报告：M1 先把闭环的信号层跑通。"""

from __future__ import annotations

from datetime import date
from typing import Any

from psycopg import Connection


def _day(day: date | None) -> date:
    return day or date.today()


def sample_traces(
    conn: Connection[dict],
    *,
    day: date | None = None,
    random_n: int = 40,
    negative_n: int = 30,
) -> list[dict[str, Any]]:
    """按负反馈 + 随机对照抽样；同一请求只保留一条。"""
    target = _day(day)
    rows: list[dict[str, Any]] = []

    negative = conn.execute(
        """
        SELECT DISTINCT t.request_id, t.query, t.created_at, 'negative' AS source
        FROM rag.request_traces t
        JOIN rag.feedback_events f ON f.request_id = t.request_id
        WHERE t.created_at::date = %s AND f.value = 'bad'
        ORDER BY t.created_at DESC
        LIMIT %s
        """,
        (target, negative_n),
    ).fetchall()
    rows.extend(negative)

    random_rows = conn.execute(
        """
        SELECT request_id, query, created_at, 'random' AS source
        FROM rag.request_traces
        WHERE created_at::date = %s
        ORDER BY random()
        LIMIT %s
        """,
        (target, random_n),
    ).fetchall()

    seen = {str(row["request_id"]) for row in rows}
    for row in random_rows:
        if str(row["request_id"]) not in seen:
            rows.append(row)
            seen.add(str(row["request_id"]))
    return rows


def daily_summary(conn: Connection[dict], *, day: date | None = None) -> dict[str, Any]:
    target = _day(day)
    total = conn.execute(
        "SELECT count(*) AS n FROM rag.request_traces WHERE created_at::date = %s",
        (target,),
    ).fetchone()
    feedback = conn.execute(
        """
        SELECT value, count(*) AS n
        FROM rag.feedback_events
        WHERE created_at::date = %s
        GROUP BY value
        ORDER BY n DESC
        """,
        (target,),
    ).fetchall()
    reasons = conn.execute(
        """
        SELECT reason, count(*) AS n
        FROM rag.feedback_events
        WHERE created_at::date = %s AND reason IS NOT NULL
        GROUP BY reason
        ORDER BY n DESC
        """,
        (target,),
    ).fetchall()
    latency = conn.execute(
        """
        SELECT
            percentile_cont(0.5) WITHIN GROUP (
                ORDER BY (latency_ms->>'total_ms')::float
            ) AS p50,
            percentile_cont(0.95) WITHIN GROUP (
                ORDER BY (latency_ms->>'total_ms')::float
            ) AS p95
        FROM rag.request_traces
        WHERE created_at::date = %s AND latency_ms ? 'total_ms'
        """,
        (target,),
    ).fetchone()

    return {
        "date": target.isoformat(),
        "traces": int(total["n"]) if total else 0,
        "feedback": {str(row["value"]): int(row["n"]) for row in feedback},
        "reasons": {str(row["reason"]): int(row["n"]) for row in reasons},
        "latency_ms": {
            "p50": round(float(latency["p50"]), 2) if latency and latency["p50"] else None,
            "p95": round(float(latency["p95"]), 2) if latency and latency["p95"] else None,
        },
    }


__all__ = ["daily_summary", "sample_traces"]
