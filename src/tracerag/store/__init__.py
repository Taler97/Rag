"""PostgreSQL 访问层。"""

from tracerag.store.db import connect, connection
from tracerag.store.documents import (
    ensure_spec,
    get_active_spec,
    replace_document,
    set_active_spec,
)
from tracerag.store.failures import write_failure_case
from tracerag.store.jobs import Job, JobQueue, PgJobQueue
from tracerag.store.migrate import applied_versions, migrate
from tracerag.store.search import fetch_parents, row_to_evidence, search_dense
from tracerag.store.traces import get_trace, write_feedback, write_trace

__all__ = [
    "Job",
    "JobQueue",
    "PgJobQueue",
    "applied_versions",
    "connect",
    "connection",
    "ensure_spec",
    "fetch_parents",
    "get_active_spec",
    "get_trace",
    "migrate",
    "replace_document",
    "row_to_evidence",
    "search_dense",
    "set_active_spec",
    "write_feedback",
    "write_failure_case",
    "write_trace",
]
