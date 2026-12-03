"""Ingest Worker：从 job_runs 领取 ingest 任务并执行。"""

from __future__ import annotations

import logging
import time
from pathlib import Path

from tracerag.core.config import load_settings
from tracerag.ingestion.pipeline import ingest_ir
from tracerag.parsers.legacy_ir import load_ir
from tracerag.providers.embedding import build_embedder
from tracerag.store.db import connect
from tracerag.store.jobs import PgJobQueue

logger = logging.getLogger("rag.ingest")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    settings = load_settings()
    embedder = build_embedder(settings)
    conn = connect(settings.database.dsn)
    queue = PgJobQueue(conn)
    logger.info("ingest worker started, dsn=%s", settings.database.dsn.split("@")[-1])

    while True:
        job = queue.claim("ingest")
        conn.commit()
        if job is None:
            time.sleep(5)
            continue
        logger.info("job claimed id=%s attempts=%s", job.id, job.attempts)
        try:
            payload = job.payload
            ir = load_ir(payload["ir_path"])
            source_path = Path(payload["source_path"]) if payload.get("source_path") else None
            archive = Path(payload["archive_root"]) if payload.get("archive_root") else None
            result = ingest_ir(
                conn,
                ir=ir,
                embedder=embedder,
                source_path=source_path,
                storage_root=archive,
            )
            conn.commit()
            queue.ack(job.id)
            conn.commit()
            logger.info("job done id=%s chunks=%s", job.id, result.chunk_count)
        except Exception as exc:
            conn.rollback()
            queue.fail(job.id, f"{type(exc).__name__}: {exc}")
            conn.commit()
            logger.exception("job failed id=%s", job.id)


if __name__ == "__main__":
    main()
