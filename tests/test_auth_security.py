from __future__ import annotations

import time

import jwt
import pytest

from tracerag.auth.security import (
    TokenError,
    captcha_svg,
    create_access_token,
    decode_access_token,
    hash_captcha,
    hash_email_code,
    hash_password,
    new_captcha_code,
    normalize_email,
    verify_password,
)
from tracerag.core.config import AuthConfig


def test_password_roundtrip_and_reject() -> None:
    encoded = hash_password("correct horse battery")
    assert verify_password("correct horse battery", encoded)
    assert not verify_password("wrong password", encoded)
    assert encoded.startswith("scrypt$")


def test_jwt_roundtrip_and_tamper() -> None:
    cfg = AuthConfig(jwt_secret="x" * 40, jwt_issuer="test", jwt_audience="demo")
    token = create_access_token("user-1", "a@example.com", cfg)
    payload = decode_access_token(token, cfg)
    assert payload["sub"] == "user-1"
    assert payload["email"] == "a@example.com"
    with pytest.raises(TokenError):
        decode_access_token(token + "x", cfg)


def test_jwt_expired() -> None:
    """
    过期校验由 PyJWT 依据 token 里的 ``exp`` 完成，因此直接签一个过期 token。

    不再用 monkeypatch 改 ``time.time``：PyJWT 走的是 ``datetime.now``，
    打补丁只会让测试看起来通过而实际没验证到。
    """
    cfg = AuthConfig(jwt_secret="y" * 40, access_ttl_minutes=1)
    now = int(time.time())
    payload = {
        "sub": "user-1",
        "email": "a@example.com",
        "iss": cfg.jwt_issuer,
        "aud": cfg.jwt_audience,
        "iat": now - 600,
        "exp": now - 60,
        "type": "access",
    }
    token = jwt.encode(payload, cfg.jwt_secret, algorithm="HS256")

    with pytest.raises(TokenError):
        decode_access_token(token, cfg)


def test_captcha_and_email_code_hashes() -> None:
    code = new_captcha_code()
    svg = captcha_svg(code)
    assert "<svg" in svg
    assert code[0] in svg
    assert hash_captcha("secret", "id", code.lower()) == hash_captcha(
        "secret", "id", code.upper()
    )
    assert hash_email_code("secret", "a@example.com", "register", "123456") != (
        hash_email_code("secret", "a@example.com", "register", "654321")
    )


def test_normalize_email() -> None:
    assert normalize_email("  A@Example.COM ") == "a@example.com"
    with pytest.raises(ValueError):
        normalize_email("not-an-email")
