"""Eval / Autopilot Service 的 M0 骨架。"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

app = FastAPI(title="rag-eval", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "eval"}


@app.get("/v1/eval/reports/{run_id}")
def report(run_id: str) -> None:
    raise HTTPException(status_code=501, detail=f"M2 实现评测报告: {run_id}")
