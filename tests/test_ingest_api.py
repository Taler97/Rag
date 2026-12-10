"""Ingest HTTP 服务的冒烟：路由能注册、缺用户库时明确拒绝。

这个测试的价值在**导入**：``Form``/``File`` 需要 ``python-multipart``，
缺依赖时 FastAPI 在注册路由阶段就抛错，容器会直接起不来。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tracerag.ingestion import api as ingest_api
from tracerag.ingestion import upload as upload_module


def test_routes_are_registered() -> None:
    paths = {route.path for route in ingest_api.app.routes}
    assert "/v1/uploads" in paths
    assert "/v1/jobs/{job_id}" in paths


def test_health_reports_user_db_state(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from tracerag.core.config import Settings

    monkeypatch.setattr(ingest_api, "get_settings", lambda: Settings())
    with TestClient(ingest_api.app) as client:
        body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["user_db"] == "missing"


def test_upload_without_user_db_returns_503(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from tracerag.core.config import Settings

    monkeypatch.setattr(ingest_api, "get_settings", lambda: Settings())
    with TestClient(ingest_api.app) as client:
        response = client.post(
            "/v1/uploads",
            files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")},
            data={"user_id": "u1"},
        )
    assert response.status_code == 503


def test_upload_rejects_unsupported_type(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from tracerag.core.config import Settings

    settings = Settings(
        database={"user_dsn": "postgresql://nobody@127.0.0.1:1/none"},
        storage={"root": tmp_path},
    )
    monkeypatch.setattr(ingest_api, "get_settings", lambda: settings)
    with TestClient(ingest_api.app) as client:
        response = client.post(
            "/v1/uploads",
            files={"file": ("a.exe", b"MZ", "application/octet-stream")},
            data={"user_id": "u1"},
        )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "unsupported_type"
    assert not list(tmp_path.rglob("*.exe"))


def test_allowed_suffixes_cover_docs() -> None:
    assert upload_module.ALLOWED_SUFFIXES == {".pdf", ".docx", ".md", ".txt"}
