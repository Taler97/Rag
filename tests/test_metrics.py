from __future__ import annotations

from tracerag.api import app as app_module


def test_metrics_route_is_registered() -> None:
    paths = {getattr(route, "path", "") for route in app_module.app.routes}

    assert "/metrics" in paths


def test_metrics_expose_query_series() -> None:
    """网关的 /metrics/query 代理的就是这份输出，指标名要稳定。"""
    text = app_module.generate_latest().decode("utf-8")

    assert "tracerag_query_total" in text
    assert "tracerag_query_latency_seconds" in text
    assert "tracerag_query_cost_cny_total" in text
    assert "tracerag_citation_check_total" in text


def test_metrics_endpoint_returns_prometheus_text() -> None:
    response = app_module.metrics()

    assert response.status_code == 200
    assert response.media_type.startswith("text/plain")
    assert b"tracerag_query_total" in response.body
