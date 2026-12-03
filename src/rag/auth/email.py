"""邮件发送：生产 SMTP，开发模式写日志。"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from typing import Protocol

from rag.core.config import AuthConfig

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
        message["Subject"] = "RAG 知识库注册验证码"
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


def build_email_sender(cfg: AuthConfig) -> EmailSender:
    if cfg.smtp_host:
        return SmtpEmailSender(cfg)
    if cfg.email_dev_mode:
        return LoggingEmailSender()
    raise RuntimeError("未配置 SMTP，且 auth.email_dev_mode=false")


__all__ = ["EmailSender", "LoggingEmailSender", "SmtpEmailSender", "build_email_sender"]
