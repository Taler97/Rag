"""docling 映射逻辑：用假对象覆盖标签/坐标/表格，不依赖 torch。"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from tracerag.ir.docling_parser import to_document_ir
from tracerag.ir.models import BlockType, Role
from tracerag.ir.parser import ParseError


def prov(
    page_no: int,
    *,
    left: float,
    top: float,
    right: float,
    bottom: float,
    origin: str = "TOPLEFT",
) -> Any:
    return SimpleNamespace(
        page_no=page_no,
        bbox=SimpleNamespace(l=left, t=top, r=right, b=bottom, coord_origin=origin),
    )


def doc_with(*, texts: list[Any], tables: list[Any] | None = None) -> Any:
    return SimpleNamespace(
        pages={1: SimpleNamespace(size=SimpleNamespace(width=612.0, height=792.0))},
        texts=texts,
        tables=tables or [],
    )


def item(
    text: str, label: str, *, page_no: int = 1, left: float = 72, top: float = 100
) -> Any:
    return SimpleNamespace(
        text=text,
        label=label,
        prov=[prov(page_no, left=left, top=top, right=400, bottom=top + 12)],
    )


def test_labels_map_to_blocks_and_roles() -> None:
    doc = doc_with(
        texts=[
            item("Battery Review", "title", top=60),
            item("2 Materials", "section_header", top=90),
            item("Body paragraph.", "text", top=120),
            item("SMC Bulletin", "page_header", top=10),
            item("Page 1", "page_footer", top=770),
            item("Figure 1 caption", "caption", top=200),
        ]
    )

    ir = to_document_ir(doc, doc_id="doc_docling1", parser_version="2.151.1")

    blocks = ir.pages[0].blocks
    assert blocks[0].type is BlockType.TITLE and blocks[0].level == 1
    assert blocks[1].type is BlockType.TITLE and blocks[1].level == 2
    assert blocks[2].role is Role.BODY
    assert blocks[3].role is Role.HEADER
    assert blocks[4].role is Role.FOOTER
    assert blocks[5].role is Role.CAPTION
    assert ir.provenance.parser_id == "docling"
    assert ir.provenance.parser_version == "2.151.1"


def test_bbox_is_normalized_top_left_origin() -> None:
    doc = doc_with(texts=[item("Body", "text", left=72, top=60)])

    ir = to_document_ir(doc, doc_id="doc_docling2")

    bbox = ir.pages[0].blocks[0].bbox
    assert bbox is not None
    assert abs(bbox.x0 - 72 / 612) < 1e-6
    assert abs(bbox.y0 - 60 / 792) < 1e-6
    assert abs(bbox.y1 - 72 / 792) < 1e-6


def test_bbox_flips_for_bottom_left_origin() -> None:
    """docling 默认可能是左下原点；y 不翻转会让页码引用上下颠倒。"""
    flipped = SimpleNamespace(
        page_no=1,
        bbox=SimpleNamespace(l=72, t=84, r=400, b=60, coord_origin="BOTTOMLEFT"),
    )
    doc = doc_with(texts=[SimpleNamespace(text="Body", label="text", prov=[flipped])])

    ir = to_document_ir(doc, doc_id="doc_docling3")

    bbox = ir.pages[0].blocks[0].bbox
    assert bbox is not None
    assert bbox.y0 < bbox.y1
    assert abs(bbox.y0 - (792 - 84) / 792) < 1e-6
    assert abs(bbox.y1 - (792 - 60) / 792) < 1e-6


def test_table_becomes_table_block() -> None:
    cells = [["材料", "容量"], ["NMC", "200"]]
    grid = [[SimpleNamespace(text=cell) for cell in row] for row in cells]
    table = SimpleNamespace(
        data=SimpleNamespace(grid=grid),
        prov=[prov(1, left=72, top=300, right=500, bottom=400)],
    )
    doc = doc_with(texts=[item("Body", "text")], tables=[table])

    ir = to_document_ir(doc, doc_id="doc_docling4")

    table_blocks = [b for b in ir.pages[0].blocks if b.type is BlockType.TABLE]
    assert len(table_blocks) == 1
    assert table_blocks[0].table == cells


def test_blocks_are_ordered_and_ids_unique() -> None:
    doc = doc_with(
        texts=[
            item("one", "text", top=100),
            item("two", "text", top=140),
            item("three", "text", top=180),
        ]
    )

    ir = to_document_ir(doc, doc_id="doc_docling5")

    blocks = ir.pages[0].blocks
    assert [b.order for b in blocks] == [0, 1, 2]
    assert len({b.id for b in blocks}) == len(blocks)


def test_multiple_pages_are_materialized() -> None:
    doc = SimpleNamespace(
        pages={
            1: SimpleNamespace(size=SimpleNamespace(width=612.0, height=792.0)),
            2: SimpleNamespace(size=SimpleNamespace(width=612.0, height=792.0)),
        },
        texts=[item("p2 only", "text", page_no=2, top=100)],
        tables=[],
    )

    ir = to_document_ir(doc, doc_id="doc_docling6")

    assert ir.page_count == 2
    assert len(ir.pages) == 2
    assert ir.pages[0].blocks == []
    assert ir.pages[1].blocks[0].content == "p2 only"


def test_empty_document_is_rejected() -> None:
    doc = doc_with(texts=[])

    with pytest.raises(ParseError) as excinfo:
        to_document_ir(doc, doc_id="doc_docling7")
    assert excinfo.value.reason == "empty_text_layer"


def test_item_with_multiple_provenance_creates_one_block() -> None:
    """段落跨栏/跨页时 docling 会给多条 prov；按 prov 各建一块等于复制正文。"""
    multi = SimpleNamespace(
        text="跨栏段落正文",
        label="text",
        prov=[
            prov(1, left=72, top=100, right=300, bottom=112),
            prov(1, left=320, top=100, right=560, bottom=112),
            prov(1, left=72, top=130, right=300, bottom=142),
        ],
    )
    doc = doc_with(texts=[multi])

    ir = to_document_ir(doc, doc_id="doc_docling9")

    blocks = ir.pages[0].blocks
    assert len(blocks) == 1
    assert (blocks[0].content or "").count("跨栏段落正文") == 1


def test_furniture_is_kept_when_iterate_items_skips_it() -> None:
    """docling 的 iterate_items() 不返回页眉页脚，但它们对排除页码仍有用。"""
    body = item("正文段落。", "text", top=200)
    header = item("某刊 2024 年第 3 期", "page_header", top=10)

    doc = SimpleNamespace(
        pages={1: SimpleNamespace(size=SimpleNamespace(width=612.0, height=792.0))},
        texts=[body, header],
        tables=[],
        iterate_items=lambda: [(body, 0)],
    )

    ir = to_document_ir(doc, doc_id="doc_docling10")

    roles = {block.role.value for block in ir.pages[0].blocks}
    assert "header" in roles
    assert any("某刊" in (block.content or "") for block in ir.pages[0].blocks)


def test_missing_docling_reports_install_hint(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tracerag.ir.docling_parser import DoclingParser

    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setitem(sys.modules, "docling", None)
    monkeypatch.setitem(sys.modules, "docling.document_converter", None)

    with pytest.raises(ParseError) as excinfo:
        DoclingParser().parse(path, doc_id="doc_docling8")
    assert excinfo.value.reason == "missing_dependency"
    assert "tracerag[docling]" in excinfo.value.detail
