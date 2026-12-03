"""Ingest Service 的 M0 骨架：上传与任务状态占位。"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

app = FastAPI(title="rag-ingest", version="0.1.0")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "ingest"}


@app.post("/v1/documents")
def upload() -> None:
    raise HTTPException(status_code=501, detail="M1 实现上传、归档与 job_runs 入队")


@app.get("/v1/jobs/{job_id}")
def job(job_id: int) -> None:
    raise HTTPException(status_code=501, detail=f"M1 实现任务查询: {job_id}")
