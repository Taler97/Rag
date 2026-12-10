"""用户上传：校验、落盘、pending 行、入队。

配额不在这里做——配额属于 demo 业务（公共库的 demo_usage_daily），由 BFF 预占；
ingest 服务只负责"文件收进来、任务排进去"。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from psycopg import Connection

from tracerag.core.config import Settings
from tracerag.store.jobs import PgJobQueue

ALLOWED_SUFFIXES = {".pdf", ".docx", ".md", ".txt"}
MAX_BYTES = 20 * 1024 * 1024

_MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".txt": "text/plain",
}


class UploadError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class UploadResult:
    doc_id: str
    job_id: int | None
    content_hash: str
    duplicate: bool


def doc_id_for(owner_id: str, digest: str) -> str:
    """同一用户重复上传同一内容 → 同一个 doc_id，天然去重。"""
    return "doc_" + hashlib.sha256(f"{owner_id}:{digest}".encode()).hexdigest()[:16]


def ensure_allowed(filename: str, content: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise UploadError(
            "unsupported_type", f"只支持 {sorted(ALLOWED_SUFFIXES)}，收到 {suffix or '(无扩展名)'}"
        )
    if not content:
        raise UploadError("empty_file", "文件为空")
    if len(content) > MAX_BYTES:
        raise UploadError("too_large", f"文件超过 {MAX_BYTES // 1024 // 1024} MB 上限")
    return suffix


def store_upload(
    settings: Settings, *, owner_id: str, filename: str, content: bytes
) -> tuple[str, str, Path, str]:
    """返回 (doc_id, content_hash, 落盘路径, mime)。"""
    suffix = ensure_allowed(filename, content)
    digest = hashlib.sha256(content).hexdigest()
    doc_id = doc_id_for(owner_id, digest)
    # 与 CLI 归档同一布局：<root>/<doc_id>/source/<file>，下载接口不用特殊处理。
    target = Path(settings.storage.root) / doc_id / "source" / f"{doc_id}{suffix}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return doc_id, digest, target, _MIME[suffix]


def enqueue_upload(
    conn: Connection[dict],
    *,
    doc_id: str,
    owner_id: str,
    path: Path,
    digest: str,
    mime: str,
    filename: str = "",
) -> UploadResult:
    """建/复用 pending 行并入队；已完成同一内容时直接返回（不重复消耗）。"""
    existing = conn.execute(
        """
        SELECT doc_id FROM rag.documents
         WHERE owner_id = %s AND content_hash = %s AND status = 'indexed'
         LIMIT 1
        """,
        (owner_id, digest),
    ).fetchone()
    if existing is not None:
        return UploadResult(str(existing["doc_id"]), None, digest, True)

    conn.execute(
        """
        INSERT INTO rag.documents (
            doc_id, doc_version, source_uri, mime, page_count,
            parser_id, parser_version, ir_version, content_hash, status, owner_id, title
        ) VALUES (%s, 1, %s, %s, 0, 'pending', 'pending', 'v1', %s, 'pending', %s, %s)
        ON CONFLICT (doc_id) DO UPDATE
           SET status = 'pending', error = NULL, source_uri = EXCLUDED.source_uri,
               title = EXCLUDED.title
        """,
        (doc_id, str(path), mime, digest, owner_id, Path(filename).stem or None),
    )
    job_id = PgJobQueue(conn).enqueue(
        "ingest_file",
        {
            "doc_id": doc_id,
            "owner_id": owner_id,
            "path": str(path),
            "filename": filename,
        },
    )
    conn.commit()
    return UploadResult(doc_id, job_id, digest, False)


__all__ = [
    "ALLOWED_SUFFIXES",
    "MAX_BYTES",
    "UploadError",
    "UploadResult",
    "doc_id_for",
    "ensure_allowed",
    "enqueue_upload",
    "store_upload",
]
