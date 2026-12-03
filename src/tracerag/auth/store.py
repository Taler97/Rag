"""Auth 服务的数据访问；只依赖 psycopg。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg import Connection


def create_user(conn: Connection[dict], email: str, password_hash: str) -> dict[str, Any]:
    row = conn.execute(
        "INSERT INTO rag.auth_users (id, email, password_hash) "
        "VALUES (%s, %s, %s) "
        "RETURNING id::text, email, status, created_at",
        (str(uuid4()), email, password_hash),
    ).fetchone()
    if row is None:
        raise RuntimeError("创建用户失败")
    return row


def get_user_by_email(conn: Connection[dict], email: str) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT id::text, email, password_hash, status, created_at, last_login_at "
        "FROM rag.auth_users WHERE email = %s",
        (email,),
    ).fetchone()


def get_user_by_id(conn: Connection[dict], user_id: str) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT id::text, email, status, created_at, last_login_at "
        "FROM rag.auth_users WHERE id = %s",
        (user_id,),
    ).fetchone()


def touch_login(conn: Connection[dict], user_id: str) -> None:
    conn.execute("UPDATE rag.auth_users SET last_login_at = now() WHERE id = %s", (user_id,))


def insert_email_code(
    conn: Connection[dict],
    *,
    email: str,
    purpose: str,
    code_hash: str,
    expires_at: datetime,
    request_ip: str | None,
) -> None:
    conn.execute(
        "INSERT INTO rag.auth_email_codes "
        "(id, email, purpose, code_hash, expires_at, request_ip) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (str(uuid4()), email, purpose, code_hash, expires_at, request_ip),
    )


def count_email_codes(
    conn: Connection[dict], *, email: str, purpose: str, since: datetime
) -> int:
    row = conn.execute(
        "SELECT count(*) AS n FROM rag.auth_email_codes "
        "WHERE email = %s AND purpose = %s AND created_at >= %s",
        (email, purpose, since),
    ).fetchone()
    return int(row["n"]) if row else 0


def latest_email_code(
    conn: Connection[dict], *, email: str, purpose: str
) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT id::text, code_hash, attempts, expires_at, consumed_at, created_at "
        "FROM rag.auth_email_codes "
        "WHERE email = %s AND purpose = %s "
        "ORDER BY created_at DESC LIMIT 1",
        (email, purpose),
    ).fetchone()


def bump_code_attempts(conn: Connection[dict], code_id: str) -> None:
    conn.execute(
        "UPDATE rag.auth_email_codes SET attempts = attempts + 1 WHERE id = %s",
        (code_id,),
    )


def consume_email_code(conn: Connection[dict], code_id: str) -> None:
    conn.execute(
        "UPDATE rag.auth_email_codes SET consumed_at = now() WHERE id = %s",
        (code_id,),
    )


def insert_captcha(
    conn: Connection[dict],
    *,
    captcha_id: str,
    code_hash: str,
    expires_at: datetime,
    request_ip: str | None,
) -> None:
    conn.execute(
        "INSERT INTO rag.auth_captchas "
        "(id, code_hash, expires_at, request_ip) VALUES (%s, %s, %s, %s)",
        (captcha_id, code_hash, expires_at, request_ip),
    )


def get_captcha(conn: Connection[dict], captcha_id: str) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT id::text, code_hash, expires_at, consumed_at "
        "FROM rag.auth_captchas WHERE id = %s",
        (captcha_id,),
    ).fetchone()


def consume_captcha(conn: Connection[dict], captcha_id: str) -> None:
    conn.execute(
        "UPDATE rag.auth_captchas SET consumed_at = now() WHERE id = %s",
        (captcha_id,),
    )


def record_login(
    conn: Connection[dict],
    *,
    email: str,
    user_id: str | None,
    success: bool,
    reason: str | None,
    request_ip: str | None,
    user_agent: str | None,
) -> None:
    conn.execute(
        "INSERT INTO rag.auth_login_events "
        "(email, user_id, success, reason, request_ip, user_agent) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (email, user_id, success, reason, request_ip, user_agent),
    )


def count_failed_logins(
    conn: Connection[dict], *, email: str, since: datetime
) -> int:
    row = conn.execute(
        "SELECT count(*) AS n FROM rag.auth_login_events "
        "WHERE email = %s AND success = false AND created_at >= %s",
        (email, since),
    ).fetchone()
    return int(row["n"]) if row else 0


def insert_refresh_token(
    conn: Connection[dict],
    *,
    user_id: str,
    token_hash: str,
    expires_at: datetime,
    request_ip: str | None,
    user_agent: str | None,
) -> None:
    conn.execute(
        "INSERT INTO rag.auth_refresh_tokens "
        "(id, user_id, token_hash, expires_at, request_ip, user_agent) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (str(uuid4()), user_id, token_hash, expires_at, request_ip, user_agent),
    )


def get_active_refresh_token(
    conn: Connection[dict], token_hash: str
) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT id::text, user_id::text, expires_at, revoked_at "
        "FROM rag.auth_refresh_tokens "
        "WHERE token_hash = %s AND revoked_at IS NULL AND expires_at > now()",
        (token_hash,),
    ).fetchone()


def revoke_refresh_token(conn: Connection[dict], token_id: str) -> None:
    conn.execute(
        "UPDATE rag.auth_refresh_tokens SET revoked_at = now() WHERE id = %s",
        (token_id,),
    )


__all__ = [
    "bump_code_attempts",
    "consume_captcha",
    "consume_email_code",
    "count_email_codes",
    "count_failed_logins",
    "create_user",
    "get_active_refresh_token",
    "get_captcha",
    "get_user_by_email",
    "get_user_by_id",
    "insert_captcha",
    "insert_email_code",
    "insert_refresh_token",
    "latest_email_code",
    "record_login",
    "revoke_refresh_token",
    "touch_login",
]
