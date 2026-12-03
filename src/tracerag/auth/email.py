"""邮件发送：生产 Resend / SMTP，开发模式写日志。"""

from __future__ import annotations

import logging
import smtplib
import time
from email.message import EmailMessage
from typing import Protocol

import httpx

from tracerag.core.config import AuthConfig

logger = logging.getLogger(__name__)


class EmailSender(Protocol):
    def send_code(self, to: str, code: str, ttl_seconds: int) -> None: ...


class LoggingEmailSender:
    def send_code(self, to: str, code: str, ttl_seconds: int) -> None:
        logger.warning(
            "email_dev_mode: verification code for %s is %s (ttl=%ss)", to, code, ttl_seconds
        )


class SmtpEmailSender:
    def __init__(self, cfg: AuthConfig) -> None:
        self._cfg = cfg

    def send_code(self, to: str, code: str, ttl_seconds: int) -> None:
        message = EmailMessage()
        message["Subject"] = "traceRag 注册验证码"
        message["From"] = self._cfg.smtp_from
        message["To"] = to
        message.set_content(
            f"你的注册验证码是：{code}\n\n"
            f"{ttl_seconds // 60} 分钟内有效。若不是你本人操作，请忽略这封邮件。"
        )
        with smtplib.SMTP(
            self._cfg.smtp_host, self._cfg.smtp_port, timeout=15
        ) as client:
            if self._cfg.smtp_starttls:
                client.starttls()
            if self._cfg.smtp_user:
                client.login(self._cfg.smtp_user, self._cfg.smtp_password)
            client.send_message(message)


class ResendEmailSender:
    """Resend HTTP API：https://resend.com/docs/api-reference/emails/send-email。"""

    _RETRYABLE = frozenset({429, 500, 502, 503, 504})

    def __init__(
        self,
        *,
        api_key: str,
        from_address: str,
        base_url: str = "https://api.resend.com",
        timeout: float = 15.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise RuntimeError("缺少 resend_api_key")
        if not from_address:
            raise RuntimeError("缺少 resend_from")
        self._from = from_address
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._client = client or httpx.Client(
            base_url=base_url,
            headers=self._headers,
            timeout=timeout,
        )

    def send_code(self, to: str, code: str, ttl_seconds: int) -> None:
        payload = {
            "from": self._from,
            "to": [to],
            "subject": "traceRag 注册验证码",
            "text": (
                f"你的注册验证码是：{code}\n\n"
                f"{ttl_seconds // 60} 分钟内有效。若不是你本人操作，请忽略这封邮件。"
            ),
        }
        last_error = ""
        for attempt in range(4):
            if attempt:
                time.sleep(min(0.5 * 2 ** (attempt - 1), 8.0))
            try:
                response = self._client.post("/emails", json=payload, headers=self._headers)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code in {200, 201}:
                return
            last_error = f"HTTP {response.status_code}: {response.text[:200]}"
            if response.status_code not in self._RETRYABLE:
                raise RuntimeError(f"Resend 发送失败 {last_error}")
        raise RuntimeError(f"Resend 重试失败 {last_error}")


def build_email_sender(cfg: AuthConfig) -> EmailSender:
    provider = cfg.email_provider.strip().lower()
    if provider in {"", "auto"}:
        if cfg.resend_api_key:
            provider = "resend"
        elif cfg.smtp_host:
            provider = "smtp"
        else:
            provider = "log"
    if provider == "resend":
        return ResendEmailSender(
            api_key=cfg.resend_api_key,
            from_address=cfg.resend_from,
            base_url=cfg.resend_base_url,
        )
    if provider == "smtp":
        return SmtpEmailSender(cfg)
    if provider == "log":
        if not cfg.email_dev_mode:
            raise RuntimeError("email_provider=log 时必须开启 email_dev_mode")
        return LoggingEmailSender()
    raise RuntimeError(f"不支持的 email_provider: {cfg.email_provider}")


__all__ = [
    "EmailSender",
    "LoggingEmailSender",
    "ResendEmailSender",
    "SmtpEmailSender",
    "build_email_sender",
]
