"""认证中心：邮箱验证码注册、图形验证码登录、JWT/刷新令牌签发。"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from tracerag.auth import store
from tracerag.auth.email import build_email_sender
from tracerag.auth.security import (
    TokenError,
    captcha_svg,
    create_access_token,
    decode_access_token,
    hash_captcha,
    hash_email_code,
    hash_password,
    hash_refresh_token,
    new_captcha_code,
    new_email_code,
    new_refresh_token,
    normalize_email,
    validate_password,
    verify_password,
)
from tracerag.core.config import AuthConfig, Settings, get_settings
from tracerag.store.db import connection

app = FastAPI(title="traceRag Auth", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().auth.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
)


class RegisterCodeRequest(BaseModel):
    email: str


class RegisterCodeResponse(BaseModel):
    sent: bool
    expires_in: int
    debug_code: str | None = None


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)
    code: str = Field(pattern=r"^\d{6}$")


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=128)
    captcha_id: str
    captcha_code: str = Field(min_length=1, max_length=12)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=200)


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user_id: str
    email: str


class UserResponse(BaseModel):
    id: str
    email: str
    status: str
    created_at: str


class CaptchaResponse(BaseModel):
    captcha_id: str
    image_svg: str
    expires_in: int


def _settings() -> Settings:
    return get_settings()


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _bearer(authorization: Annotated[str | None, Header()] = None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="缺少 Bearer token")
    return authorization.split(" ", 1)[1].strip()


def _cfg(settings: Settings) -> AuthConfig:
    return settings.auth


def _issue(
    conn: Any,
    *,
    user_id: str,
    email: str,
    settings: Settings,
    request: Request,
) -> TokenResponse:
    cfg = _cfg(settings)
    access = create_access_token(user_id, email, cfg)
    refresh = new_refresh_token()
    store.insert_refresh_token(
        conn,
        user_id=user_id,
        token_hash=hash_refresh_token(refresh),
        expires_at=datetime.now(UTC) + timedelta(days=cfg.refresh_ttl_days),
        request_ip=_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return TokenResponse(
        access_token=access,
        refresh_token=refresh,
        expires_in=cfg.access_ttl_minutes * 60,
        user_id=user_id,
        email=email,
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "auth"}


@app.post("/v1/auth/register/code", response_model=RegisterCodeResponse)
def register_code(body: RegisterCodeRequest, request: Request) -> RegisterCodeResponse:
    settings = _settings()
    cfg = _cfg(settings)
    try:
        email = normalize_email(body.email)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    now = datetime.now(UTC)
    with connection(settings.database.dsn) as conn:
        user = store.get_user_by_email(conn, email)
        if user is not None:
            raise HTTPException(status_code=409, detail="邮箱已注册")
        recent = store.count_email_codes(
            conn,
            email=email,
            purpose="register",
            since=now - timedelta(hours=1),
        )
        if recent >= 5:
            raise HTTPException(status_code=429, detail="验证码请求过多，请稍后再试")
        latest = store.latest_email_code(conn, email=email, purpose="register")
        if latest is not None and latest.get("created_at"):
            created = latest["created_at"]
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
            if (now - created).total_seconds() < cfg.email_code_resend_seconds:
                raise HTTPException(status_code=429, detail="验证码发送过于频繁")
        code = new_email_code()
        store.insert_email_code(
            conn,
            email=email,
            purpose="register",
            code_hash=hash_email_code(cfg.jwt_secret, email, "register", code),
            expires_at=now + timedelta(seconds=cfg.email_code_ttl_seconds),
            request_ip=_ip(request),
        )
        conn.commit()
    try:
        build_email_sender(cfg).send_code(email, code, cfg.email_code_ttl_seconds)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="验证码邮件发送失败") from exc
    return RegisterCodeResponse(
        sent=True,
        expires_in=cfg.email_code_ttl_seconds,
        debug_code=code if cfg.email_dev_mode else None,
    )


@app.post("/v1/auth/register", response_model=TokenResponse)
def register(body: RegisterRequest, request: Request) -> TokenResponse:
    settings = _settings()
    cfg = _cfg(settings)
    try:
        email = normalize_email(body.email)
        validate_password(body.password)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    now = datetime.now(UTC)
    with connection(settings.database.dsn) as conn:
        if store.get_user_by_email(conn, email) is not None:
            raise HTTPException(status_code=409, detail="邮箱已注册")
        code_row = store.latest_email_code(conn, email=email, purpose="register")
        if code_row is None or code_row.get("consumed_at") is not None:
            raise HTTPException(status_code=400, detail="验证码无效或已使用")
        expires_at = code_row["expires_at"]
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            raise HTTPException(status_code=400, detail="验证码已过期")
        if int(code_row.get("attempts", 0)) >= 5:
            raise HTTPException(status_code=429, detail="验证码尝试次数过多")
        expected = hash_email_code(cfg.jwt_secret, email, "register", body.code)
        if not hmac.compare_digest(expected, code_row["code_hash"]):
            store.bump_code_attempts(conn, code_row["id"])
            conn.commit()
            raise HTTPException(status_code=400, detail="验证码错误")
        store.consume_email_code(conn, code_row["id"])
        try:
            user = store.create_user(conn, email, hash_password(body.password))
        except UniqueViolation as exc:
            conn.rollback()
            raise HTTPException(status_code=409, detail="邮箱已注册") from exc
        tokens = _issue(
            conn,
            user_id=user["id"],
            email=email,
            settings=settings,
            request=request,
        )
        conn.commit()
    return tokens


@app.get("/v1/auth/captcha", response_model=CaptchaResponse)
def captcha(request: Request) -> CaptchaResponse:
    settings = _settings()
    cfg = _cfg(settings)
    captcha_id = str(uuid4())
    code = new_captcha_code()
    with connection(settings.database.dsn) as conn:
        store.insert_captcha(
            conn,
            captcha_id=captcha_id,
            code_hash=hash_captcha(cfg.jwt_secret, captcha_id, code),
            expires_at=datetime.now(UTC) + timedelta(seconds=cfg.captcha_ttl_seconds),
            request_ip=_ip(request),
        )
        conn.commit()
    return CaptchaResponse(
        captcha_id=captcha_id,
        image_svg=captcha_svg(code),
        expires_in=cfg.captcha_ttl_seconds,
    )


@app.post("/v1/auth/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request) -> TokenResponse:
    settings = _settings()
    cfg = _cfg(settings)
    try:
        email = normalize_email(body.email)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    now = datetime.now(UTC)
    with connection(settings.database.dsn) as conn:
        cap = store.get_captcha(conn, body.captcha_id)
        if cap is None or cap.get("consumed_at") is not None:
            raise HTTPException(status_code=400, detail="图形验证码无效或已使用")
        expires_at = cap["expires_at"]
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            raise HTTPException(status_code=400, detail="图形验证码已过期")
        store.consume_captcha(conn, body.captcha_id)
        expected = hash_captcha(cfg.jwt_secret, body.captcha_id, body.captcha_code)
        if not hmac.compare_digest(expected, cap["code_hash"]):
            conn.commit()
            raise HTTPException(status_code=400, detail="图形验证码错误")
        failures = store.count_failed_logins(
            conn, email=email, since=now - timedelta(minutes=15)
        )
        if failures >= 10:
            conn.commit()
            raise HTTPException(status_code=429, detail="登录失败过多，请稍后再试")
        user = store.get_user_by_email(conn, email)
        if user is None or not verify_password(body.password, user["password_hash"]):
            store.record_login(
                conn,
                email=email,
                user_id=user["id"] if user else None,
                success=False,
                reason="bad_credentials",
                request_ip=_ip(request),
                user_agent=request.headers.get("user-agent"),
            )
            conn.commit()
            raise HTTPException(status_code=401, detail="邮箱或密码错误")
        if user["status"] != "active":
            conn.commit()
            raise HTTPException(status_code=403, detail="账号不可用")
        store.touch_login(conn, user["id"])
        store.record_login(
            conn,
            email=email,
            user_id=user["id"],
            success=True,
            reason=None,
            request_ip=_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
        tokens = _issue(
            conn,
            user_id=user["id"],
            email=email,
            settings=settings,
            request=request,
        )
        conn.commit()
    return tokens


@app.post("/v1/auth/refresh", response_model=TokenResponse)
def refresh(body: RefreshRequest, request: Request) -> TokenResponse:
    settings = _settings()
    with connection(settings.database.dsn) as conn:
        row = store.get_active_refresh_token(conn, hash_refresh_token(body.refresh_token))
        if row is None:
            raise HTTPException(status_code=401, detail="refresh token 无效")
        user = store.get_user_by_id(conn, row["user_id"])
        if user is None or user["status"] != "active":
            raise HTTPException(status_code=403, detail="账号不可用")
        store.revoke_refresh_token(conn, row["id"])
        tokens = _issue(
            conn,
            user_id=user["id"],
            email=user["email"],
            settings=settings,
            request=request,
        )
        conn.commit()
    return tokens


@app.get("/v1/auth/me", response_model=UserResponse)
def me(token: Annotated[str, Depends(_bearer)]) -> UserResponse:
    settings = _settings()
    try:
        payload = decode_access_token(token, _cfg(settings))
    except TokenError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    with connection(settings.database.dsn) as conn:
        user = store.get_user_by_id(conn, str(payload["sub"]))
    if user is None:
        raise HTTPException(status_code=401, detail="用户不存在")
    return UserResponse(
        id=user["id"],
        email=user["email"],
        status=user["status"],
        created_at=str(user["created_at"]),
    )


@app.post("/v1/auth/logout")
def logout(body: LogoutRequest) -> dict[str, bool]:
    settings = _settings()
    if body.refresh_token:
        with connection(settings.database.dsn) as conn:
            row = store.get_active_refresh_token(
                conn, hash_refresh_token(body.refresh_token)
            )
            if row is not None:
                store.revoke_refresh_token(conn, row["id"])
                conn.commit()
    return {"ok": True}


__all__ = ["app"]
