from __future__ import annotations

from fastapi.testclient import TestClient

from demo.app import app


def test_demo_health_and_index() -> None:
    client = TestClient(app)
    assert client.get("/health").json()["status"] == "ok"
    page = client.get("/")
    assert page.status_code == 200
    assert "traceRag" in page.text


def test_demo_ask_requires_login() -> None:
    client = TestClient(app)
    response = client.post("/api/ask", json={"query": "test"})
    assert response.status_code == 401
