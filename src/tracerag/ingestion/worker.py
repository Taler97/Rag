"""Ingest Worker：从 job_runs 领取任务并执行。

支持两类任务：

- ``ingest_file``：用户上传的原始文件 → 解析 → 切块 → 向量化（跑在用户库上）；
- ``ingest``：已有的 IR 文件（批量导入/评测用）。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from tracerag.core.config import load_settings
from tracerag.ingestion.pipeline import IngestResult, ingest_ir
from tracerag.ir.parser import parse_file
from tracerag.parsers.legacy_ir import load_ir
from tracerag.providers.embedding import build_embedder
from tracerag.store.db import connect
from tracerag.store.documents import set_active_spec
from tracerag.store.jobs import Job, PgJobQueue

logger = logging.getLogger("rag.ingest")


def _run_file(conn, embedder, job: Job) -> IngestResult:  # type: ignore[no-untyped-def]
    payload = job.payload
    path = Path(str(payload["path"]))
    doc_id = str(payload["doc_id"])
    ir = parse_file(path, doc_id=doc_id)
    result = ingest_ir(
        conn,
        ir=ir,
        embedder=embedder,
        source_path=path,
        owner_id=payload.get("owner_id"),
    )
    # 解析会重建 documents 行，标题要在之后补回去（上传时只有原始文件名）。
    filename = str(payload.get("filename") or "")
    if filename:
        conn.execute(
            "UPDATE rag.documents SET title = %s WHERE doc_id = %s",
            (Path(filename).stem or None, doc_id),
        )
    # 用户库第一次入库时没有 active_spec，这里补上。
    set_active_spec(conn, embedder.spec.spec_id)
    return result


def _run_ir(conn, embedder, job: Job) -> IngestResult:  # type: ignore[no-untyped-def]
    payload = job.payload
    ir = load_ir(payload["ir_path"])
    source_path = Path(payload["source_path"]) if payload.get("source_path") else None
    archive = Path(payload["archive_root"]) if payload.get("archive_root") else None
    return ingest_ir(
        conn,
        ir=ir,
        embedder=embedder,
        source_path=source_path,
        storage_root=archive,
    )


def _mark_failed(conn, job: Job, error: str) -> None:
    doc_id = (job.payload or {}).get("doc_id")
    if doc_id:
        conn.execute(
            "UPDATE rag.documents SET status = 'failed', error = %s WHERE doc_id = %s",
            (error, doc_id),
        )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    settings = load_settings()
    embedder = build_embedder(settings)
    # 上传任务在用户库；配置了 user_dsn 就优先消费用户库队列。
    dsn = settings.database.user_dsn or settings.database.dsn
    conn = connect(dsn)
    queue = PgJobQueue(conn)
    logger.info("ingest worker started, dsn=%s", dsn.split("@")[-1])

    while True:
        job = queue.claim("ingest_file") or queue.claim("ingest")
        conn.commit()
        if job is None:
            time.sleep(5)
            continue
        logger.info("job claimed id=%s kind=%s attempts=%s", job.id, job.kind, job.attempts)
        try:
            result = _run_file(conn, embedder, job) if job.kind == "ingest_file" else _run_ir(
                conn, embedder, job
            )
            conn.commit()
            queue.ack(job.id)
            conn.commit()
            logger.info("job done id=%s chunks=%s", job.id, result.chunk_count)
        except Exception as exc:
            conn.rollback()
            error = f"{type(exc).__name__}: {exc}"
            _mark_failed(conn, job, error)
            queue.fail(job.id, error)
            conn.commit()
            logger.exception("job failed id=%s", job.id)


if __name__ == "__main__":
    main()
