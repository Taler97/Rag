from __future__ import annotations

from tracerag.chunking import ChunkerConfig, chunk_document
from tracerag.eval.datasets import Qrel
from tracerag.eval.locator import resolve_qrels, span_overlaps
from tracerag.ir.models import Block, BlockType, DocumentIR, Page, Provenance, Role


def _doc() -> DocumentIR:
    return DocumentIR(
        doc_id="doc_locator",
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
                        content="储能规模",
                    ),
                    Block(
                        id="p1b001",
                        type=BlockType.TEXT,
                        order=1,
                        content="新能源基地配置新型储能约五千万千瓦。",
                    ),
                ],
            )
        ],
        provenance=Provenance(parser_id="test", parser_version="1"),
    )


def test_chunks_carry_page_char_spans() -> None:
    chunks = chunk_document(_doc(), ChunkerConfig(target_tokens=512))
    assert len(chunks) == 1
    spans = chunks[0].meta["char_spans"]
    assert spans[0] == {"page": 1, "start": 0, "end": 4}
    # 页面文本："储能规模\n新能源基地配置新型储能约五千万千瓦。"
    assert spans[1]["start"] == 5
    assert span_overlaps(
        spans,
        page=1,
        char_start=spans[1]["start"],
        char_end=spans[1]["end"],
    )


def test_span_overlap_is_half_open_and_page_bound() -> None:
    spans = [{"page": 1, "start": 10, "end": 20}]
    assert span_overlaps(spans, page=1, char_start=9, char_end=11)
    assert not span_overlaps(spans, page=1, char_start=20, char_end=30)
    assert not span_overlaps(spans, page=2, char_start=9, char_end=11)
    assert not span_overlaps(spans, page=1, char_start=5, char_end=5)


class _Rows:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict]:
        return self._rows


class _Conn:
    def execute(self, query: str, params):
        if "FROM rag.documents" in query:
            return _Rows([{"doc_id": "d1", "content_hash": "a" * 64}])
        if "FROM rag.chunks" in query:
            return _Rows(
                [
                    {
                        "chunk_id": "c1",
                        "doc_id": "d1",
                        "page_from": 1,
                        "page_to": 1,
                        "meta": {"char_spans": [{"page": 1, "start": 10, "end": 20}]},
                    },
                    {
                        "chunk_id": "c2",
                        "doc_id": "d1",
                        "page_from": 2,
                        "page_to": 2,
                        "meta": {"char_spans": [{"page": 2, "start": 0, "end": 5}]},
                    },
                ]
            )
        raise AssertionError(query)


def test_resolve_qrels_maps_span_to_chunk() -> None:
    qrels = [
        Qrel(query_id="q1", doc_content_hash="a" * 64, page=1, char_start=12, char_end=18)
    ]
    resolved = resolve_qrels(_Conn(), qrels)  # type: ignore[arg-type]
    assert resolved["q1"].chunk_ids == {"c1"}
    assert resolved["q1"].unresolved == 0


def test_resolve_qrels_reports_no_overlap() -> None:
    qrels = [
        Qrel(query_id="q1", doc_content_hash="a" * 64, page=1, char_start=30, char_end=40)
    ]
    resolved = resolve_qrels(_Conn(), qrels)  # type: ignore[arg-type]
    assert resolved["q1"].chunk_ids == set()
    assert resolved["q1"].unresolved == 1
