"""RGB（zh_fact）基准数据入库。

每条 RGB 记录包含 positive / positive_wrong / negative 三种 passage；
按 passage 建 chunk，positive 作为检索金标，positive_wrong 用作反事实干扰。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from psycopg import Connection
from pydantic import BaseModel, Field, field_validator

from tracerag.chunking import Chunk, ChunkType, estimate_tokens
from tracerag.ir.models import Block, BlockType, DocumentIR, Page, Provenance, Role
from tracerag.providers.embedding import Embedder
from tracerag.store.documents import ensure_spec, replace_document, set_active_spec

PassageType = Literal["positive", "positive_wrong", "negative"]


class RgbRecord(BaseModel):
    id: int
    query: str
    answer: str
    fakeanswer: str = ""
    positive: list[str] = Field(default_factory=list)
    positive_wrong: list[str] = Field(default_factory=list)
    negative: list[str] = Field(default_factory=list)

    @field_validator("answer", "fakeanswer", mode="before")
    @classmethod
    def _join_answers(cls, value: object) -> str:
        if isinstance(value, list):
            return "；".join(str(item) for item in value)
        return str(value or "")

    @field_validator("positive", "positive_wrong", "negative", mode="before")
    @classmethod
    def _wrap_passages(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        if isinstance(value, (list, tuple)):
            return [str(item) for item in value]
        return [str(value)]


@dataclass(frozen=True)
class RgbIngestResult:
    rgb_id: int
    doc_id: str
    chunks: int
    gold_chunks: int


def load_rgb(path: str | Path) -> list[RgbRecord]:
    return [
        RgbRecord.model_validate(json.loads(line))
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def doc_id_for(rgb_id: int) -> str:
    return f"rgb_zh_fact_{rgb_id:03d}"


def record_chunks(record: RgbRecord) -> tuple[list[Chunk], list[str]]:
    """把三种 passage 转成 chunk；返回 chunks 与 positive 金标 id。"""
    doc_id = doc_id_for(record.id)
    chunks: list[Chunk] = []
    gold: list[str] = []
    groups: list[tuple[PassageType, list[str]]] = [
        ("positive", record.positive),
        ("positive_wrong", record.positive_wrong),
        ("negative", record.negative),
    ]
    for passage_type, passages in groups:
        for passage in passages:
            text = passage.strip()
            if not text:
                continue
            index = len(chunks)
            chunk_id = f"{doc_id}:v1:{index:05d}"
            chunks.append(
                Chunk(
                    chunk_id=chunk_id,
                    doc_id=doc_id,
                    doc_version=1,
                    index=index,
                    type=ChunkType.TEXT,
                    text=text,
                    section_path=[],
                    page_from=1,
                    page_to=1,
                    block_ids=["p1b000"],
                    token_count=max(1, estimate_tokens(text)),
                    meta={"rgb_id": record.id, "passage_type": passage_type},
                )
            )
            if passage_type == "positive":
                gold.append(chunk_id)
    return chunks, gold


def _record_ir(record: RgbRecord, chunks: list[Chunk]) -> DocumentIR:
    combined = "\n".join(chunk.text for chunk in chunks)
    return DocumentIR(
        doc_id=doc_id_for(record.id),
        doc_version=1,
        source_mime="text/plain",
        page_count=1,
        pages=[
            Page(
                no=1,
                width=612,
                height=792,
                blocks=[
                    Block(
                        id="p1b000",
                        type=BlockType.TEXT,
                        order=0,
                        role=Role.BODY,
                        content=combined,
                    )
                ],
            )
        ],
        provenance=Provenance(parser_id="rgb", parser_version="1"),
    )


def ingest_rgb(
    conn: Connection[dict],
    *,
    records: list[RgbRecord],
    embedder: Embedder,
    activate: bool = False,
) -> list[RgbIngestResult]:
    ensure_spec(conn, embedder.spec)
    results: list[RgbIngestResult] = []
    for record in records:
        chunks, gold = record_chunks(record)
        if not chunks:
            continue
        vectors = embedder.embed_documents([chunk.text for chunk in chunks])
        ir = _record_ir(record, chunks)
        raw = record.model_dump_json().encode("utf-8")
        replace_document(
            conn,
            ir=ir,
            chunks=chunks,
            vectors=vectors,
            source_uri=f"rgb://zh_fact/{record.id}",
            content_hash=hashlib.sha256(raw).hexdigest(),
            spec_id=embedder.spec.spec_id,
            chunker_version="rgb-passage-v1",
            chunk_params={"source": "rgb_zh_fact"},
        )
        conn.commit()
        results.append(
            RgbIngestResult(
                rgb_id=record.id,
                doc_id=ir.doc_id,
                chunks=len(chunks),
                gold_chunks=len(gold),
            )
        )
    if activate:
        set_active_spec(conn, embedder.spec.spec_id)
        conn.commit()
    return results


__all__ = [
    "RgbIngestResult",
    "RgbRecord",
    "doc_id_for",
    "ingest_rgb",
    "load_rgb",
    "record_chunks",
]
