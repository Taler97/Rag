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
from tracerag.store.documents import (
    get_document,
    list_documents,
    restore_documents,
    set_active_spec,
    soft_delete_documents,
)
from tracerag.store.migrate import migrate
from tracerag.store.search import fetch_chunks

DSN = os.environ.get("TRACERAG_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")

SPEC = EmbeddingSpec(model_id="hash-doc-lifecycle", dim=1024)


def _ir(doc_id: str, text: str) -> DocumentIR:
    return DocumentIR(
        doc_id=doc_id,
        source_mime="text/plain",
        page_count=1,
        pages=[
            Page(
                no=1,
                width=612,
                height=792,
                blocks=[
                    Block(
                        id="p1b0",
                        type=BlockType.TITLE,
                        order=0,
                        role=Role.SECTION_HEADER,
                        level=1,
                        content="标题",
                    ),
                    Block(id="p1b1", type=BlockType.TEXT, order=1, content=text),
                ],
            )
        ],
        provenance=Provenance(parser_id="test", parser_version="1"),
    )


@pytest.fixture()
def corpus():
    assert DSN
    migrate(DSN)
    conn = connect(DSN)
    embedder = HashEmbedder(SPEC)
    settings = Settings(
        database={"dsn": DSN},
        models={"embedding": {"provider": "hash", "model": SPEC.model_id, "dim": SPEC.dim}},
    )
    doc_a, doc_b = "doc_lifecycle_a", "doc_lifecycle_b"
    try:
        conn.execute("DELETE FROM rag.documents WHERE doc_id = ANY(%s)", ([doc_a, doc_b],))
        ingest_ir(conn, ir=_ir(doc_a, "新能源基地应配置新型储能。"), embedder=embedder)
        ingest_ir(conn, ir=_ir(doc_b, "安全部负责解释本制度。"), embedder=embedder)
        set_active_spec(conn, embedder.spec.spec_id)
        conn.commit()
        yield conn, settings, embedder, {"a": doc_a, "b": doc_b}
    finally:
        conn.execute("DELETE FROM rag.documents WHERE doc_id = ANY(%s)", ([doc_a, doc_b],))
        conn.execute("DELETE FROM rag.active_spec")
        conn.execute("DELETE FROM rag.embedding_specs WHERE spec_id = %s", (SPEC.spec_id,))
        conn.execute("DELETE FROM rag.index_versions WHERE spec_id = %s", (SPEC.spec_id,))
        conn.commit()
        conn.close()


def _retrieved_doc_ids(conn, settings, embedder) -> set[str]:
    result = retrieve(
        conn,
        query="储能",
        embedder=embedder,
        reranker=None,
        settings=settings,
        top_k=5,
    )
    return {item.doc_id for item in result.evidence}


def _chunk_ids(conn, doc_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT chunk_id FROM rag.chunks WHERE doc_id = %s AND NOT is_parent", (doc_id,)
    ).fetchall()
    return [str(row["chunk_id"]) for row in rows]


def test_soft_delete_hides_from_search_but_keeps_trace_readable(corpus) -> None:
    conn, settings, embedder, ids = corpus

    assert _retrieved_doc_ids(conn, settings, embedder) == {ids["a"], ids["b"]}
    kept_chunks = _chunk_ids(conn, ids["a"])
    assert kept_chunks

    deleted = soft_delete_documents(conn, [ids["a"]])
    conn.commit()

    assert deleted == [ids["a"]]
    assert _retrieved_doc_ids(conn, settings, embedder) == {ids["b"]}

    # 历史 trace 回放依赖 chunk_id：软删之后仍必须能取到正文
    resolved = fetch_chunks(conn, kept_chunks)
    assert set(resolved) == set(kept_chunks)

    # 列表默认不含已删除，--all 才看得到
    assert ids["a"] not in {row["doc_id"] for row in list_documents(conn)}
    assert ids["a"] in {row["doc_id"] for row in list_documents(conn, include_deleted=True)}


def test_restore_brings_document_back(corpus) -> None:
    conn, settings, embedder, ids = corpus
    soft_delete_documents(conn, [ids["a"]])
    conn.commit()

    assert restore_documents(conn, [ids["a"]]) == [ids["a"]]
    conn.commit()

    assert _retrieved_doc_ids(conn, settings, embedder) == {ids["a"], ids["b"]}
    doc = get_document(conn, ids["a"])
    assert doc is not None and doc["status"] == "indexed"


def test_delete_is_idempotent_and_reports_nothing_second_time(corpus) -> None:
    conn, _settings, _embedder, ids = corpus

    assert soft_delete_documents(conn, [ids["a"]]) == [ids["a"]]
    assert soft_delete_documents(conn, [ids["a"]]) == []
    assert soft_delete_documents(conn, ["doc_does_not_exist"]) == []
    conn.commit()


def test_reingest_restores_deleted_document(corpus) -> None:
    """reindex 走 ingest_ir：重新入库会把 status 改回 indexed。"""
    conn, _settings, embedder, ids = corpus
    soft_delete_documents(conn, [ids["a"]])
    conn.commit()

    ingest_ir(conn, ir=_ir(ids["a"], "新能源基地应配置新型储能。"), embedder=embedder)
    conn.commit()

    doc = get_document(conn, ids["a"])
    assert doc is not None and doc["status"] == "indexed"
