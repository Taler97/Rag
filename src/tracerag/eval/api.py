"""Eval / Autopilot Service 的 M0 骨架。"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from tracerag.core.config import get_settings
from tracerag.eval.dashboard import collect_dashboard, render_dashboard
from tracerag.store.db import connect

app = FastAPI(title="traceRag Eval", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "eval"}


@app.get("/v1/eval/reports/{run_id}")
def report(run_id: str) -> None:
    raise HTTPException(status_code=501, detail=f"M2 实现评测报告: {run_id}")


def _dashboard_data() -> dict:
    settings = get_settings()
    try:
        conn = connect(settings.database.dsn)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc
    try:
        return collect_dashboard(conn)
    finally:
        conn.close()


@app.get("/v1/dashboard", response_class=HTMLResponse)
def dashboard() -> str:
    settings = get_settings()
    return render_dashboard(
        _dashboard_data(), refresh_seconds=settings.dashboard.refresh_seconds
    )


@app.get("/v1/dashboard/data")
def dashboard_data() -> dict:
    return _dashboard_data()
