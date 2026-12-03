from __future__ import annotations

import os
import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import tracerag.auth.api as api
from tracerag.core.config import Settings
from tracerag.store.db import connect
from tracerag.store.migrate import migrate

DSN = os.environ.get("TRACERAG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN")


def _captcha_code(svg: str) -> str:
    chars = re.findall(r">([A-Z2-9])</text>", svg)
    assert len(chars) == 5
    return "".join(chars)


def test_register_login_refresh_me(monkeypatch: pytest.MonkeyPatch) -> None:
    assert DSN
    migrate(DSN)
    settings = Settings(
        database={"dsn": DSN},
        auth={
            "jwt_secret": "test-secret-" + "x" * 40,
            "email_dev_mode": True,
            "email_code_resend_seconds": 10,
        },
    )
    monkeypatch.setattr(api, "get_settings", lambda: settings)
    email = f"auth-{uuid4().hex}@example.com"
    client = TestClient(api.app)
    try:
        code_resp = client.post("/v1/auth/register/code", json={"email": email})
        assert code_resp.status_code == 200
        debug_code = code_resp.json()["debug_code"]
        assert debug_code and len(debug_code) == 6
        wrong_code = "111111" if debug_code != "111111" else "222222"

        bad = client.post(
            "/v1/auth/register",
            json={"email": email, "password": "S3cure-pass!", "code": wrong_code},
        )
        assert bad.status_code == 400

        register = client.post(
            "/v1/auth/register",
            json={"email": email, "password": "S3cure-pass!", "code": debug_code},
        )
        assert register.status_code == 200, register.text
        tokens = register.json()
        assert tokens["access_token"] and tokens["refresh_token"]

        me = client.get(
            "/v1/auth/me",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        assert me.status_code == 200
        assert me.json()["email"] == email

        captcha = client.get("/v1/auth/captcha")
        assert captcha.status_code == 200
        captcha_body = captcha.json()
        login = client.post(
            "/v1/auth/login",
            json={
                "email": email,
                "password": "S3cure-pass!",
                "captcha_id": captcha_body["captcha_id"],
                "captcha_code": _captcha_code(captcha_body["image_svg"]),
            },
        )
        assert login.status_code == 200, login.text
        refreshed = client.post(
            "/v1/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}
        )
        assert refreshed.status_code == 200
        assert refreshed.json()["refresh_token"] != login.json()["refresh_token"]
    finally:
        with connect(DSN) as conn:
            conn.execute(
                "DELETE FROM rag.auth_refresh_tokens WHERE user_id IN "
                "(SELECT id FROM rag.auth_users WHERE email = %s)",
                (email,),
            )
            conn.execute("DELETE FROM rag.auth_login_events WHERE email = %s", (email,))
            conn.execute("DELETE FROM rag.auth_email_codes WHERE email = %s", (email,))
            conn.execute("DELETE FROM rag.auth_users WHERE email = %s", (email,))
            conn.commit()
