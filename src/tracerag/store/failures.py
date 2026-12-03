"""失败案例写入。"""

from __future__ import annotations

from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from tracerag.eval.attribution import Attribution


def write_failure_case(
    conn: Connection[dict],
    request_id: UUID,
    attribution: Attribution,
) -> int:
    row = conn.execute(
        """
        INSERT INTO rag.failure_cases
            (request_id, stage, subtype, confidence, evidence, suggested_action)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            request_id,
            attribution.stage,
            attribution.subtype,
            attribution.confidence,
            Jsonb(attribution.evidence),
            attribution.suggested_action,
        ),
    ).fetchone()
    if row is None:
        raise RuntimeError("failure_case 写入未返回 id")
    return int(row["id"])


__all__ = ["write_failure_case"]
