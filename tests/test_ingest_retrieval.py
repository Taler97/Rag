from __future__ import annotations

import os

import pytest

from tracerag.core.config import Settings
from tracerag.core.contracts import EmbeddingSpec
from tracerag.ingestion.pipeline import ingest_ir
from tracerag.ir.models import Block, BlockType, DocumentIR, Page, Provenance, Role
from tracerag.providers.embedding import HashEmbedder
from tracerag.retrieval import retrieve
from tracerag.store.db import connect
from tracerag.store.migrate import migrate

DSN = os.environ.get("TRACERAG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")


def _make_ir() -> DocumentIR:
    return DocumentIR(
        doc_id="doc_testm1",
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
                        type=BlockType.TITLE,
                        order=0,
                        role=Role.SECTION_HEADER,
                        level=1,
                        content="新型储能配置",
                    ),
                    Block(
                        id="p1b001",
                        type=BlockType.TEXT,
                        order=1,
                        content="新能源基地应配置新型储能，规模约为五千万千瓦。",
                    ),
                ],
            )
        ],
        provenance=Provenance(parser_id="test", parser_version="1"),
    )


def test_ingest_and_retrieve() -> None:
    assert DSN
    migrate(DSN)
    conn = connect(DSN)
    spec = EmbeddingSpec(model_id="hash-test", dim=1024)
    embedder = HashEmbedder(spec)
    settings = Settings(
        database={"dsn": DSN},
        models={"embedding": {"provider": "hash", "model": "hash-test", "dim": 1024}},
    )
    try:
        result = ingest_ir(conn, ir=_make_ir(), embedder=embedder)
        conn.commit()
        assert result.doc_id == "doc_testm1"
        assert result.child_count >= 1

        result = retrieve(
            conn,
            query="新型储能的规模是多少？",
            embedder=embedder,
            reranker=None,
            settings=settings,
            top_k=3,
        )
        assert result.evidence
        assert result.evidence[0].doc_id == "doc_testm1"
        assert result.candidates
        assert "total_ms" in result.latency_ms
    finally:
        conn.execute("DELETE FROM rag.documents WHERE doc_id = %s", ("doc_testm1",))
        conn.execute("DELETE FROM rag.active_spec")
        conn.execute("DELETE FROM rag.embedding_specs WHERE spec_id = %s", (spec.spec_id,))
        conn.execute("DELETE FROM rag.index_versions WHERE spec_id = %s", (spec.spec_id,))
        conn.commit()
        conn.close()
