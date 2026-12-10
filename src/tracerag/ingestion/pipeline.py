"""入库编排：IR → 结构切分 → 子块向量化 → 同事务落库。"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path

from psycopg import Connection

from tracerag.chunking import (
    Chunk,
    ChunkerConfig,
    chunk_document,
    chunker_params,
    chunker_version_for,
)
from tracerag.ir.models import BlockType, DocumentIR
from tracerag.providers.embedding import Embedder
from tracerag.store.documents import ensure_spec, replace_document


@dataclass(frozen=True)
class IngestResult:
    doc_id: str
    page_count: int
    chunk_count: int
    parent_count: int
    child_count: int
    source_uri: str
    content_hash: str
    elapsed_ms: int


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def file_content_hash(path: Path) -> str:
    """原件 sha256；``ingest`` 用它判断"内容没变就跳过"。"""
    return _sha256_file(path)


def _archive_source(path: Path, storage_root: Path, doc_id: str) -> Path:
    target_dir = storage_root / doc_id / "source"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / path.name
    if not target.exists():
        shutil.copy2(path, target)
    return target


def _document_title(ir: DocumentIR) -> str:
    for _, block in ir.iter_blocks():
        if block.type is BlockType.TITLE and block.content:
            return block.content.strip()
    return ""


def _embed_text(chunk: Chunk, title: str) -> str:
    """把文档标题与章节路径注入 embedding 文本；正文本身不变。"""
    parts: list[str] = []
    for part in [title, *chunk.section_path]:
        clean = (part or "").strip()
        if clean and (not parts or parts[-1] != clean):
            parts.append(clean)
    if not parts:
        return chunk.text
    return f"{' > '.join(parts)}\n{chunk.text}"


def _portable_source_uri(path: Path) -> str:
    """尽量存**相对路径**，让语料库能在换机器/换部署环境后仍然指向同一处。

    绝对路径只留在 ``source_original_uri`` 里作为线索：它是入库那次运行的环境事实，
    不该成为"引用能否回查"的前提。
    """
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return path.name


def ingest_ir(
    conn: Connection[dict],
    *,
    ir: DocumentIR,
    embedder: Embedder,
    source_path: Path | None = None,
    storage_root: Path | None = None,
    chunker_cfg: ChunkerConfig | None = None,
    owner_id: str | None = None,
) -> IngestResult:
    """写入一份文档；调用方负责 commit。"""
    from time import perf_counter

    started = perf_counter()
    cfg = chunker_cfg or ChunkerConfig()
    chunks = chunk_document(ir, cfg)
    children = [chunk for chunk in chunks if not chunk.is_parent]
    title = _document_title(ir)
    child_vectors = embedder.embed_documents([_embed_text(chunk, title) for chunk in children])
    by_id = dict(zip((chunk.chunk_id for chunk in children), child_vectors, strict=True))
    vectors = [by_id.get(chunk.chunk_id) for chunk in chunks]

    if source_path is not None and source_path.is_file():
        content_hash = _sha256_file(source_path)
        source_uri = _portable_source_uri(source_path)
        if storage_root is not None:
            source_uri = str(_archive_source(source_path, storage_root, ir.doc_id))
    else:
        content_hash = hashlib.sha256(ir.model_dump_json().encode("utf-8")).hexdigest()
        source_uri = f"ir://{ir.doc_id}"

    ensure_spec(conn, embedder.spec)
    replace_document(
        conn,
        ir=ir,
        chunks=chunks,
        vectors=vectors,
        source_uri=source_uri,
        source_original_uri=str(source_path) if source_path else None,
        content_hash=content_hash,
        spec_id=embedder.spec.spec_id,
        chunker_version=chunker_version_for(cfg),
        chunk_params=chunker_params(cfg),
        owner_id=owner_id,
    )
    return IngestResult(
        doc_id=ir.doc_id,
        page_count=ir.page_count,
        chunk_count=len(chunks),
        parent_count=len(chunks) - len(children),
        child_count=len(children),
        source_uri=source_uri,
        content_hash=content_hash,
        elapsed_ms=int((perf_counter() - started) * 1000),
    )


__all__ = ["IngestResult", "file_content_hash", "ingest_ir"]
