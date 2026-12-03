from __future__ import annotations

from fastapi.testclient import TestClient

import tracerag.eval.api as api
from tracerag.core.config import Settings


def _data() -> dict:
    return {
        "generated_at": "2026-12-03T00:00:00+00:00",
        "traces": {"n": 1, "p95_ms": 100.0, "avg_cost_cny": 0.01},
        "gate_counts": [],
        "arm_counts": [],
        "experiments": [],
        "failures": [],
        "configs": [],
        "param_count": 0,
        "reports": {},
    }


def test_dashboard_endpoint_uses_refresh(monkeypatch) -> None:
    monkeypatch.setattr(api, "_dashboard_data", _data)
    monkeypatch.setattr(api, "get_settings", lambda: Settings(dashboard={"refresh_seconds": 5}))
    client = TestClient(api.app)
    response = client.get("/v1/dashboard")
    assert response.status_code == 200
    assert 'http-equiv="refresh" content="5"' in response.text
    assert client.get("/v1/dashboard/data").json()["traces"]["n"] == 1
