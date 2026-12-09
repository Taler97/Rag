from __future__ import annotations

import time

import jwt
import pytest

from tracerag.auth.security import TokenError, create_access_token, decode_access_token
from tracerag.core.config import AuthConfig

CFG = AuthConfig(
    jwt_secret="unit-test-secret-0123456789abcdef",
    jwt_issuer="rag-auth",
    jwt_audience="rag-demo",
    access_ttl_minutes=30,
)
OTHER_SECRET = "another-secret-0123456789abcdefg"


def _payload(**overrides: object) -> dict[str, object]:
    now = int(time.time())
    base: dict[str, object] = {
        "sub": "user_1",
        "email": "a@b.com",
        "iss": CFG.jwt_issuer,
        "aud": CFG.jwt_audience,
        "iat": now,
        "exp": now + 600,
        "jti": "abc",
        "type": "access",
    }
    base.update(overrides)
    return base


def test_roundtrip() -> None:
    token = create_access_token("user_1", "a@b.com", CFG)

    claims = decode_access_token(token, CFG)

    assert claims["sub"] == "user_1"
    assert claims["email"] == "a@b.com"
    assert claims["type"] == "access"


def test_expired_token_is_rejected() -> None:
    now = int(time.time())
    token = jwt.encode(
        _payload(iat=now - 1000, exp=now - 10), CFG.jwt_secret, algorithm="HS256"
    )

    with pytest.raises(TokenError):
        decode_access_token(token, CFG)


def test_wrong_secret_is_rejected() -> None:
    token = jwt.encode(_payload(), OTHER_SECRET, algorithm="HS256")

    with pytest.raises(TokenError):
        decode_access_token(token, CFG)


def test_wrong_issuer_is_rejected() -> None:
    token = jwt.encode(_payload(iss="evil"), CFG.jwt_secret, algorithm="HS256")

    with pytest.raises(TokenError):
        decode_access_token(token, CFG)


def test_alg_none_is_rejected() -> None:
    # 未签名 token 是最常见的 JWT 绕过手法，必须被算法白名单挡住
    unsigned = jwt.encode(_payload(), key=None, algorithm="none")

    with pytest.raises(TokenError):
        decode_access_token(unsigned, CFG)


def test_refresh_type_is_rejected_as_access_token() -> None:
    token = jwt.encode(_payload(type="refresh"), CFG.jwt_secret, algorithm="HS256")

    with pytest.raises(TokenError):
        decode_access_token(token, CFG)


def test_tampered_payload_is_rejected() -> None:
    token = create_access_token("user_1", "a@b.com", CFG)
    header, payload, signature = token.split(".")
    tampered = f"{header}.{payload[:-4]}AAAA.{signature}"

    with pytest.raises(TokenError):
        decode_access_token(tampered, CFG)


def test_missing_subject_is_rejected() -> None:
    payload = _payload()
    payload.pop("sub")
    token = jwt.encode(payload, CFG.jwt_secret, algorithm="HS256")

    with pytest.raises(TokenError):
        decode_access_token(token, CFG)
