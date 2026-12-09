from __future__ import annotations

import os
from pathlib import Path

import pytest

from tracerag.answer.assemble import assemble
from tracerag.core.contracts import Evidence
from tracerag.ingestion.pipeline import _portable_source_uri

DSN = os.environ.get("TRACERAG_TEST_DSN")


def _evidence(chunk_id: str, section: list[str]) -> Evidence:
    return Evidence(
        chunk_id=chunk_id,
        doc_id="doc",
        idx=0,
        text="第二条 本办法适用于全体职工。",
        section_path=section,
        page_from=1,
        page_to=1,
    )


def test_citation_carries_section_path() -> None:
    """无分页文档（docx/纯文本）只能靠章节定位，Citation 必须带上它。"""
    result = assemble([_evidence("doc:v1:00001", ["第一章 总则"])])

    assert result.citations
    assert result.citations[0].section_path == ["第一章 总则"]


def test_citation_without_section_path_stays_empty() -> None:
    result = assemble([_evidence("doc:v1:00002", [])])

    assert result.citations[0].section_path == []


def test_portable_source_uri_uses_relative_path_under_cwd(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    nested = tmp_path / "corpus" / "制度.md"
    nested.parent.mkdir()
    nested.write_text("x", encoding="utf-8")

    assert _portable_source_uri(nested) == str(Path("corpus") / "制度.md")


def test_portable_source_uri_falls_back_to_file_name(tmp_path, monkeypatch) -> None:
    """不在当前目录树下时只存文件名，绝不把绝对路径写进 source_uri。"""
    monkeypatch.chdir(tmp_path)
    outside = Path.home() / "elsewhere" / "文.pdf"
    assert _portable_source_uri(outside) == "文.pdf"


@pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN")
def test_source_uri_is_not_absolute_after_ingest(tmp_path, monkeypatch) -> None:
    from tracerag.store.db import connect
    from tracerag.store.migrate import migrate

    migrate(DSN)
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "corpus" / "a.md"
    target.parent.mkdir()
    target.write_text("# 标题\n\n第一条 正文。\n", encoding="utf-8")

    from tracerag.chunking.structure import chunk_document
    from tracerag.ir.parser import parse_file
    from tracerag.providers.embedding import EmbeddingSpec, HashEmbedder

    ir = parse_file(target, doc_id="doc_uri_test")
    embedder = HashEmbedder(EmbeddingSpec(model_id="hash", dim=1024))
    _ = chunk_document  # 确保模块可用

    with connect(DSN) as conn:
        from tracerag.ingestion.pipeline import ingest_ir

        try:
            result = ingest_ir(conn, ir=ir, embedder=embedder, source_path=target)
            conn.commit()
            assert not Path(result.source_uri).is_absolute()
        finally:
            conn.execute("DELETE FROM rag.documents WHERE doc_id = %s", ("doc_uri_test",))
            conn.commit()


@pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN")
def test_chunk_offsets_and_source_lookup(tmp_path, monkeypatch) -> None:
    """入库后：单页块有页内字符区间，且能按 chunk_id 还原原文与上下文。"""
    from tracerag.ingestion.pipeline import ingest_ir
    from tracerag.ir.parser import parse_file
    from tracerag.providers.embedding import EmbeddingSpec, HashEmbedder
    from tracerag.store.db import connect
    from tracerag.store.documents import get_chunk_source
    from tracerag.store.migrate import migrate

    migrate(DSN)
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "制度.md"
    target.write_text(
        "# 差旅制度\n\n第一章 总则\n\n第一条 住宿标准按职级执行。\n\n第二条 超出部分自理。\n",
        encoding="utf-8",
    )

    ir = parse_file(target, doc_id="doc_offsets_test")
    embedder = HashEmbedder(EmbeddingSpec(model_id="hash", dim=1024))
    with connect(DSN) as conn:
        try:
            ingest_ir(conn, ir=ir, embedder=embedder, source_path=target)
            conn.commit()
            row = conn.execute(
                "SELECT chunk_id, char_start, char_end FROM rag.chunks "
                "WHERE doc_id = %s AND NOT is_parent ORDER BY idx LIMIT 1",
                ("doc_offsets_test",),
            ).fetchone()
            assert row["char_start"] is not None
            assert row["char_end"] > row["char_start"]

            payload = get_chunk_source(conn, str(row["chunk_id"]), context=1)
            assert payload is not None
            assert payload["location"]["char_start"] == row["char_start"]
            assert payload["document"]["source_uri"] == "制度.md"
            assert not Path(payload["document"]["source_uri"]).is_absolute()
        finally:
            conn.execute(
                "DELETE FROM rag.documents WHERE doc_id = %s", ("doc_offsets_test",)
            )
            conn.commit()


@pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN")
def test_source_lookup_missing_chunk_returns_none() -> None:
    from tracerag.store.db import connect
    from tracerag.store.documents import get_chunk_source
    from tracerag.store.migrate import migrate

    migrate(DSN)
    with connect(DSN) as conn:
        assert get_chunk_source(conn, "no-such-chunk") is None
