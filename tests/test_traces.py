from __future__ import annotations

import os
from uuid import uuid4

import pytest

from tracerag.core.contracts import Citation, GateDecision, GateVerdict, TraceRecord
from tracerag.store.db import connect
from tracerag.store.migrate import migrate
from tracerag.store.traces import get_trace, write_feedback, write_trace

DSN = os.environ.get("TRACERAG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")


def test_trace_and_feedback_roundtrip() -> None:
    assert DSN
    migrate(DSN)
    conn = connect(DSN)
    request_id = uuid4()
    try:
        trace = TraceRecord(
            request_id=request_id,
            session_id="s1",
            query="测试问题",
            config_version="c-1",
            index_version="idx-1",
            candidates=[{"chunk_id": "c1", "vec_score": 0.8}],
            gate=GateDecision(verdict=GateVerdict.PARTIAL, confidence=0.7),
            context=[{"chunk_id": "c1", "rank": 1}],
            answer="部分回答 [1]",
            citations=[
                Citation(index=1, chunk_id="c1", doc_id="d1", page_from=1, page_to=2)
            ],
            latency_ms={"embed": 12.0, "rerank": 80.0},
            cost_cny=0.001,
        )
        write_trace(conn, trace)
        conn.commit()

        loaded = get_trace(conn, request_id)
        assert loaded is not None
        assert loaded.query == "测试问题"
        assert loaded.gate is not None and loaded.gate.verdict is GateVerdict.PARTIAL
        assert loaded.citations[0].chunk_id == "c1"
        assert loaded.latency_ms["rerank"] == 80.0

        feedback_id = write_feedback(
            conn,
            request_id,
            type="explicit",
            value="bad",
            reason="citation_wrong",
            comment="引用不支持结论",
        )
        conn.commit()
        assert feedback_id > 0
    finally:
        conn.execute("DELETE FROM rag.request_traces WHERE request_id = %s", (request_id,))
        conn.commit()
        conn.close()
