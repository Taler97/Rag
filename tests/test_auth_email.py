from __future__ import annotations

import httpx
import pytest
import respx

from tracerag.auth.email import ResendEmailSender, build_email_sender
from tracerag.core.config import AuthConfig


@respx.mock
def test_resend_send_code_payload() -> None:
    route = respx.post("https://api.resend.com/emails").mock(
        return_value=httpx.Response(200, json={"id": "email-1"})
    )
    client = httpx.Client(base_url="https://api.resend.com")
    sender = ResendEmailSender(
        api_key="re_test",
        from_address="no-reply@example.com",
        client=client,
    )
    sender.send_code("customer@example.com", "123456", 600)

    request = route.calls[0].request
    assert request.headers["authorization"] == "Bearer re_test"
    body = request.read().decode()
    assert "123456" in body
    assert "customer@example.com" in body
    assert "no-reply@example.com" in body


@respx.mock
def test_resend_non_retryable_error() -> None:
    respx.post("https://api.resend.com/emails").mock(
        return_value=httpx.Response(422, json={"message": "invalid from"})
    )
    sender = ResendEmailSender(
        api_key="re_test",
        from_address="no-reply@example.com",
        client=httpx.Client(base_url="https://api.resend.com"),
    )
    with pytest.raises(RuntimeError, match="Resend 发送失败"):
        sender.send_code("customer@example.com", "123456", 600)


def test_resend_factory() -> None:
    sender = build_email_sender(
        AuthConfig(
            email_provider="resend",
            email_dev_mode=False,
            resend_api_key="re_test",
            resend_from="no-reply@example.com",
        )
    )
    assert isinstance(sender, ResendEmailSender)
