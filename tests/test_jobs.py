from __future__ import annotations

import os

import pytest

from tracerag.store.db import connect
from tracerag.store.jobs import PgJobQueue
from tracerag.store.migrate import migrate

DSN = os.environ.get("TRACERAG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")


def test_enqueue_claim_ack() -> None:
    assert DSN
    migrate(DSN)
    conn = connect(DSN)
    job_id = None
    try:
        conn.execute("DELETE FROM rag.job_runs WHERE kind = 'eval'")
        conn.commit()
        queue = PgJobQueue(conn)
        job_id = queue.enqueue("eval", {"dataset": "l1"}, max_attempts=2)
        job = queue.claim("eval")
        assert job is not None
        assert job.id == job_id
        assert job.payload == {"dataset": "l1"}
        queue.ack(job.id)
        conn.commit()
        row = conn.execute(
            "SELECT state FROM rag.job_runs WHERE id = %s", (job.id,)
        ).fetchone()
        assert row is not None and row["state"] == "done"
    finally:
        if job_id is not None:
            conn.execute("DELETE FROM rag.job_runs WHERE id = %s", (job_id,))
            conn.commit()
        conn.close()


def test_fail_marks_dead_after_max_attempts() -> None:
    assert DSN
    migrate(DSN)
    conn = connect(DSN)
    job_id = None
    try:
        conn.execute("DELETE FROM rag.job_runs WHERE kind = 'autopilot'")
        conn.commit()
        queue = PgJobQueue(conn)
        job_id = queue.enqueue("autopilot", {"tick": True}, max_attempts=1)
        job = queue.claim("autopilot")
        assert job is not None
        queue.fail(job.id, "boom")
        conn.commit()
        row = conn.execute(
            "SELECT state, error FROM rag.job_runs WHERE id = %s", (job.id,)
        ).fetchone()
        assert row is not None
        assert row["state"] == "dead"
        assert "boom" in row["error"]
    finally:
        if job_id is not None:
            conn.execute("DELETE FROM rag.job_runs WHERE id = %s", (job_id,))
            conn.commit()
        conn.close()
