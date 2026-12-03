"""PostgreSQL 访问。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row


def connect(dsn: str, *, autocommit: bool = False) -> Connection[dict]:
    if not dsn:
        raise ValueError("dsn 不能为空")
    return psycopg.connect(dsn, row_factory=dict_row, autocommit=autocommit, connect_timeout=10)


@contextmanager
def connection(dsn: str) -> Iterator[Connection[dict]]:
    conn = connect(dsn)
    try:
        yield conn
    finally:
        conn.close()


__all__ = ["connect", "connection"]
