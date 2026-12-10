"""Ingest Service：用户上传 → pending 行 → job_runs 入队；查询任务状态。

上传是异步的：这里只做轻校验与落盘，解析/向量化由 ``tracerag.ingestion.worker``
（跑在用户库上）完成。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from tracerag.core.config import get_settings
from tracerag.ingestion.upload import UploadError, enqueue_upload, store_upload
from tracerag.store.db import connect

app = FastAPI(title="rag-ingest", version="0.2.0")


@app.get("/health")
def health() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": "ingest",
        "user_db": "configured" if settings.database.user_dsn else "missing",
    }


@app.post("/v1/uploads")
async def upload(
    file: Annotated[UploadFile, File()],
    user_id: Annotated[str, Form()],
) -> dict[str, object]:
    settings = get_settings()
    if not settings.database.user_dsn:
        raise HTTPException(status_code=503, detail="未配置用户库（database.user_dsn）")
    if not user_id.strip():
        raise HTTPException(status_code=422, detail="user_id 不能为空")

    content = await file.read()
    try:
        doc_id, digest, path, mime = store_upload(
            settings, owner_id=user_id, filename=file.filename or "", content=content
        )
    except UploadError as exc:
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "message": exc.detail}
        ) from exc

    with connect(settings.database.user_dsn) as conn:
        result = enqueue_upload(
            conn,
            doc_id=doc_id,
            owner_id=user_id,
            path=path,
            digest=digest,
            mime=mime,
            filename=file.filename or "",
        )
    return {
        "doc_id": result.doc_id,
        "job_id": result.job_id,
        "duplicate": result.duplicate,
        "filename": file.filename,
        "bytes": len(content),
    }


@app.get("/v1/jobs/{job_id}")
def job(job_id: int) -> dict[str, object]:
    settings = get_settings()
    if not settings.database.user_dsn:
        raise HTTPException(status_code=503, detail="未配置用户库（database.user_dsn）")
    with connect(settings.database.user_dsn) as conn:
        row = conn.execute(
            """
            SELECT j.id, j.kind, j.state, j.attempts, j.max_attempts, j.error,
                   d.doc_id, d.status AS doc_status, d.error AS doc_error
              FROM rag.job_runs j
              LEFT JOIN rag.documents d ON d.doc_id = (j.payload ->> 'doc_id')
             WHERE j.id = %s
            """,
            (job_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"任务不存在: {job_id}")
    return dict(row)
