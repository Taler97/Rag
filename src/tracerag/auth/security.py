"""密码派生、JWT、验证码与刷新令牌的纯函数。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from html import escape
from typing import Any

import jwt

from tracerag.core.config import AuthConfig

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CAPTCHA_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_LEN = 32


class TokenError(ValueError):
    """JWT 无效、过期或签名不匹配。"""


def normalize_email(email: str) -> str:
    value = email.strip().lower()
    if len(value) > 254 or not _EMAIL_RE.match(value):
        raise ValueError("邮箱格式不正确")
    return value


def validate_password(password: str) -> None:
    if len(password) < 8:
        raise ValueError("密码至少 8 位")
    if len(password) > 128:
        raise ValueError("密码最多 128 位")


def hash_password(password: str) -> str:
    validate_password(password)
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_LEN,
    )
    return "$".join(
        [
            "scrypt",
            str(_SCRYPT_N),
            str(_SCRYPT_R),
            str(_SCRYPT_P),
            _b64(salt),
            _b64(digest),
        ]
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algo, n_raw, r_raw, p_raw, salt_raw, digest_raw = encoded.split("$")
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_unb64(salt_raw),
            n=int(n_raw),
            r=int(r_raw),
            p=int(p_raw),
            dklen=len(_unb64(digest_raw)),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, _unb64(digest_raw))


def create_access_token(user_id: str, email: str, cfg: AuthConfig) -> str:
    """签发 HS256 access token。

    用 PyJWT 而不是自己拼 base64+HMAC：编解码的边角（padding、算法混淆、
    时间声明校验）由库负责，这里只保留业务 claims。
    """
    now = int(time.time())
    payload: dict[str, Any] = {
        "sub": user_id,
        "email": email,
        "iss": cfg.jwt_issuer,
        "aud": cfg.jwt_audience,
        "iat": now,
        "exp": now + cfg.access_ttl_minutes * 60,
        "jti": secrets.token_hex(12),
        "type": "access",
    }
    return jwt.encode(payload, cfg.jwt_secret, algorithm="HS256")


def decode_access_token(token: str, cfg: AuthConfig) -> dict[str, Any]:
    """校验并返回 claims。

    算法白名单固定为 HS256（防 alg 混淆）；iss/aud/exp/iat 由 PyJWT 校验；
    业务侧只额外要求 ``sub`` 存在且 ``type == "access"``。
    """
    try:
        payload = jwt.decode(
            token,
            cfg.jwt_secret,
            algorithms=["HS256"],
            audience=cfg.jwt_audience,
            issuer=cfg.jwt_issuer,
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError(f"token 无效: {exc}") from exc
    if payload.get("type") != "access":
        raise TokenError("token 类型错误")
    if not isinstance(payload.get("sub"), str) or not payload["sub"]:
        raise TokenError("token 缺少 sub")
    return payload


def new_email_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_email_code(secret: str, email: str, purpose: str, code: str) -> str:
    message = f"email-code:{purpose}:{email}:{code}".encode()
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def new_captcha_code(length: int = 5) -> str:
    return "".join(secrets.choice(_CAPTCHA_ALPHABET) for _ in range(length))


def hash_captcha(secret: str, captcha_id: str, code: str) -> str:
    message = f"captcha:{captcha_id}:{code.upper()}".encode()
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def captcha_svg(code: str, *, width: int = 160, height: int = 56) -> str:
    """生成无第三方依赖的 SVG 图形验证码。"""
    code = code.upper()
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#f3f5f8"/>',
    ]
    for _ in range(6):
        x1 = secrets.randbelow(width)
        y1 = secrets.randbelow(height)
        x2 = secrets.randbelow(width)
        y2 = secrets.randbelow(height)
        color = f"#{secrets.randbelow(0xBFBFBF):06x}"
        parts.append(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
            f'stroke="{color}" stroke-width="1"/>'
        )
    for index, char in enumerate(code):
        x = 24 + index * 24
        y = 36 + secrets.randbelow(7)
        rotate = secrets.randbelow(25) - 12
        color = f"#{secrets.randbelow(0x7F7F7F):06x}"
        parts.append(
            f'<text x="{x}" y="{y}" transform="rotate({rotate} {x} {y})" '
            f'font-family="monospace" font-size="28" font-weight="700" '
            f'fill="{color}">{escape(char)}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


__all__ = [
    "TokenError",
    "captcha_svg",
    "create_access_token",
    "decode_access_token",
    "hash_captcha",
    "hash_email_code",
    "hash_password",
    "hash_refresh_token",
    "new_captcha_code",
    "new_email_code",
    "new_refresh_token",
    "normalize_email",
    "validate_password",
    "verify_password",
]
