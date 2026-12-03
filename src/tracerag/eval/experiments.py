"""实验记录：创建、读取、结束 canary。"""

from __future__ import annotations

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from tracerag.eval.cooldown import StartDecision, evaluate_start


def create_experiment(
    conn: Connection[dict],
    *,
    param: str,
    from_value: float,
    to_value: float,
    config_version: str,
    hypothesis: str = "",
) -> str:
    row = conn.execute(
        """
        INSERT INTO rag.experiments
            (hypothesis, param, from_value, to_value, config_version)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id
        """,
        (hypothesis, param, from_value, to_value, config_version),
    ).fetchone()
    if row is None:
        raise RuntimeError("experiment 写入未返回 id")
    return str(row["id"])


def get_experiment(conn: Connection[dict], experiment_id: str) -> dict[str, Any] | None:
    if not experiment_id:
        return None
    return conn.execute(
        "SELECT * FROM rag.experiments WHERE id::text = %s",
        (experiment_id,),
    ).fetchone()


def update_decision(
    conn: Connection[dict],
    experiment_id: str,
    *,
    decision: str,
    metrics: dict[str, Any] | None = None,
    rollback_version: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE rag.experiments
        SET decision = %s, canary_metrics = COALESCE(%s, canary_metrics),
            rollback_version = COALESCE(%s, rollback_version),
            ended_at = CASE WHEN %s = 'running' THEN NULL ELSE now() END
        WHERE id::text = %s
        """,
        (decision, Jsonb(metrics or {}), rollback_version, decision, experiment_id),
    )


def canary_start_decision(
    conn: Connection[dict],
    param: str,
    *,
    cooldown_days: int = 7,
    max_changes_per_week: int = 5,
) -> StartDecision:
    rollback_rows = conn.execute(
        """
        SELECT COALESCE(ended_at, started_at) AS at
        FROM rag.experiments
        WHERE param = %s AND decision = 'rolled_back'
        """,
        (param,),
    ).fetchall()
    experiment_rows = conn.execute(
        "SELECT started_at AS at FROM rag.experiments WHERE param = %s",
        (param,),
    ).fetchall()
    return evaluate_start(
        rollback_times=[row["at"] for row in rollback_rows if row["at"] is not None],
        experiment_times=[row["at"] for row in experiment_rows if row["at"] is not None],
        cooldown_days=cooldown_days,
        max_changes_per_week=max_changes_per_week,
    )


__all__ = [
    "canary_start_decision",
    "create_experiment",
    "get_experiment",
    "update_decision",
]
