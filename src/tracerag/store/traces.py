"""请求 trace 与反馈的读写。"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.types.json import Jsonb

from tracerag.core.contracts import AnswerSupport, Citation, GateDecision, TraceRecord


def _json(value: Any) -> Jsonb | None:
    return None if value is None else Jsonb(value)


def write_trace(conn: Connection[dict], trace: TraceRecord) -> None:
    conn.execute(
        """
        INSERT INTO rag.request_traces (
            request_id, session_id, arm, experiment_id, query, config_version, index_version,
            candidates, gate, context, answer, citations, support, latency_ms, cost_cny
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            trace.request_id,
            trace.session_id,
            trace.arm,
            trace.experiment_id,
            trace.query,
            trace.config_version,
            trace.index_version,
            _json(trace.candidates),
            _json(trace.gate.model_dump(mode="json") if trace.gate else None),
            _json(trace.context),
            trace.answer,
            _json([c.model_dump(mode="json") for c in trace.citations]),
            _json(trace.support.model_dump(mode="json") if trace.support else None),
            _json(trace.latency_ms),
            trace.cost_cny,
        ),
    )


def _trace_from_row(row: dict[str, Any]) -> TraceRecord:
    gate = row["gate"]
    citations = row["citations"] or []
    return TraceRecord(
        request_id=row["request_id"],
        session_id=row["session_id"],
        arm=row.get("arm") or "control",
        experiment_id=row.get("experiment_id"),
        query=row["query"],
        config_version=row["config_version"],
        index_version=row["index_version"],
        candidates=row["candidates"] or [],
        gate=GateDecision.model_validate(gate) if gate else None,
        context=row["context"] or [],
        answer=row["answer"],
        citations=[Citation.model_validate(c) for c in citations],
        support=AnswerSupport.model_validate(row["support"]) if row.get("support") else None,
        latency_ms=row["latency_ms"] or {},
        cost_cny=float(row["cost_cny"] or 0.0),
    )


def get_trace(conn: Connection[dict], request_id: str | UUID) -> TraceRecord | None:
    row = conn.execute(
        "SELECT * FROM rag.request_traces WHERE request_id = %s",
        (UUID(str(request_id)),),
    ).fetchone()
    return _trace_from_row(row) if row is not None else None


def list_traces(conn: Connection[dict], *, limit: int = 100) -> list[TraceRecord]:
    rows = conn.execute(
        "SELECT * FROM rag.request_traces ORDER BY created_at DESC LIMIT %s",
        (limit,),
    ).fetchall()
    return [_trace_from_row(row) for row in rows]


def list_traces_by_experiment(
    conn: Connection[dict], experiment_id: str, *, limit: int = 1000
) -> list[TraceRecord]:
    rows = conn.execute(
        """
        SELECT * FROM rag.request_traces
        WHERE experiment_id = %s
        ORDER BY created_at DESC
        LIMIT %s
        """,
        (experiment_id, limit),
    ).fetchall()
    return [_trace_from_row(row) for row in rows]


def write_feedback(
    conn: Connection[dict],
    request_id: str | UUID,
    *,
    type: str,
    value: str,
    reason: str | None = None,
    comment: str | None = None,
    source: str = "api",
) -> int:
    row = conn.execute(
        """
        INSERT INTO rag.feedback_events (request_id, type, value, reason, comment, source)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (UUID(str(request_id)), type, value, reason, comment, source),
    ).fetchone()
    if row is None:
        raise RuntimeError("feedback 写入未返回 id")
    return int(row["id"])


__all__ = [
    "get_trace",
    "list_traces",
    "list_traces_by_experiment",
    "write_feedback",
    "write_trace",
]
