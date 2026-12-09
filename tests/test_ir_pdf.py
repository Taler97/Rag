"""PDF 解析：分词/分栏/页边距用纯函数测，真实 PDF 只在装了 pdfplumber 时测。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tracerag.ir.models import BBox, Block, BlockType, Page, Role
from tracerag.ir.parser import ParseError, parse_file
from tracerag.ir.pdf import (
    Line,
    Word,
    blocks_for_page,
    demote_repeated_margins,
    detect_gutter,
    group_lines,
    split_blocks,
)


def _word(
    text: str, *, x0: float, top: float, size: float = 12.0, width: float | None = None
) -> Word:
    extent = width if width is not None else size * 0.6 * len(text)
    return Word(
        text=text, x0=x0, top=top, x1=x0 + extent, bottom=top + size, size=size
    )


def test_words_on_same_baseline_get_spaces() -> None:
    """pdfplumber 的词框很紧，不能靠词距阈值补空格，否则会粘成一个词。"""
    words = [
        _word("This", x0=72, top=100),
        _word("is", x0=100, top=100),
        _word("the", x0=112, top=100),
    ]

    lines = group_lines(words)

    assert [line.text for line in lines] == ["This is the"]


def test_cjk_words_join_without_spaces() -> None:
    words = [_word("储能", x0=72, top=100), _word("配置", x0=110, top=100)]

    lines = group_lines(words)

    assert [line.text for line in lines] == ["储能配置"]


def test_lines_are_grouped_by_baseline() -> None:
    words = [
        _word("first", x0=72, top=100),
        _word("second", x0=72, top=140),
    ]

    lines = group_lines(words)

    assert [line.text for line in lines] == ["first", "second"]


def test_large_gap_splits_blocks() -> None:
    lines = [
        Line(text="第一段", x0=72, top=100, x1=200, bottom=112, size=12),
        Line(text="第二段", x0=72, top=300, x1=200, bottom=312, size=12),
    ]

    blocks = split_blocks(lines)

    assert len(blocks) == 2


def test_heading_is_its_own_block() -> None:
    lines = [
        Line(text="第一章 总则", x0=72, top=100, x1=300, bottom=124, size=20),
        Line(text="第一条 正文。", x0=72, top=130, x1=300, bottom=142, size=12),
        Line(text="第二条 正文。", x0=72, top=148, x1=300, bottom=160, size=12),
    ]

    blocks = split_blocks(lines)

    assert [len(block) for block in blocks] == [1, 2]


def _two_column_words() -> list[Word]:
    words = [
        # 全宽标题：横跨两栏，词距小，不应被切开
        _word("Stack", x0=72, top=80, size=18),
        _word("Pressure", x0=140, top=80, size=18),
        _word("in", x0=240, top=80, size=18),
        _word("Batteries", x0=268, top=80, size=18),
    ]
    for row in range(5):
        top = 120 + row * 14
        words.append(_word(f"left{row}", x0=72, top=top))
        words.append(_word(f"right{row}", x0=322, top=top))
    return words


def test_two_column_page_is_split() -> None:
    lines = group_lines(_two_column_words())
    gutter = detect_gutter(lines, 612.0)

    # 空白中心落在左栏末字与右栏首字之间即可，不必在页宽正中间
    assert gutter is not None and 108 < gutter < 322

    blocks = blocks_for_page(lines, page_no=1, width=612.0, height=792.0)

    assert len(blocks) == 3
    assert blocks[0].type is BlockType.TITLE
    left_text = blocks[1].content or ""
    right_text = blocks[2].content or ""
    assert "left0" in left_text and "right0" not in left_text
    assert "right0" in right_text and "left0" not in right_text


def test_single_column_page_has_no_gutter() -> None:
    # 单栏正文的词距很小；这里显式给宽词，避免造出假的栏间空白
    words = [
        _word(f"word{r}{c}", x0=72 + c * 60, top=100 + r * 14, width=56)
        for r in range(5)
        for c in range(7)
    ]

    lines = group_lines(words)

    assert detect_gutter(lines, 612.0) is None


def test_bbox_is_normalized_and_non_degenerate() -> None:
    lines = [Line(text="正文", x0=72, top=700, x1=300, bottom=712, size=12)]

    blocks = blocks_for_page(lines, page_no=3, width=612, height=792)

    assert len(blocks) == 1
    bbox = blocks[0].bbox
    assert bbox is not None
    assert bbox.page == 3
    for value in (bbox.x0, bbox.y0, bbox.x1, bbox.y1):
        assert 0.0 <= value <= 1.0
    assert bbox.x0 < bbox.x1
    assert bbox.y0 < bbox.y1
    assert abs(bbox.x0 - 72 / 612) < 1e-6


def test_title_level_follows_font_size() -> None:
    body = 12.0
    lines = [
        Line(text="大标题", x0=72, top=80, x1=300, bottom=110, size=body * 1.8),
        Line(text="正文段落。", x0=72, top=120, x1=300, bottom=132, size=body),
    ]

    blocks = blocks_for_page(lines, page_no=1, width=612, height=792)

    assert blocks[0].type is BlockType.TITLE
    assert blocks[0].level == 1
    assert blocks[1].type is BlockType.TEXT


def _page_with_margin(page_no: int, header: str) -> Page:
    return Page(
        no=page_no,
        width=612.0,
        height=792.0,
        blocks=[
            Block(
                id=f"p{page_no}-b0001",
                type=BlockType.TEXT,
                order=0,
                content=header,
                bbox=BBox(page=page_no, x0=0.1, y0=0.02, x1=0.9, y1=0.05),
            ),
            Block(
                id=f"p{page_no}-b0002",
                type=BlockType.TEXT,
                order=1,
                content=f"正文第 {page_no} 页。",
                bbox=BBox(page=page_no, x0=0.1, y0=0.3, x1=0.9, y1=0.8),
            ),
        ],
    )


def test_repeated_page_header_is_demoted() -> None:
    pages = [_page_with_margin(number, "SMC Bulletin Vol.10 (No.3)") for number in (1, 2, 3)]

    demoted = demote_repeated_margins(pages)

    assert demoted == 3
    assert all(page.blocks[0].role is Role.HEADER for page in pages)
    assert all(page.blocks[1].role is Role.BODY for page in pages)


def test_short_document_is_not_demoted() -> None:
    pages = [_page_with_margin(number, "同名页眉") for number in (1, 2)]

    assert demote_repeated_margins(pages) == 0


def test_missing_pdfplumber_reports_install_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setitem(sys.modules, "pdfplumber", None)

    with pytest.raises(ParseError) as excinfo:
        parse_file(path, doc_id="doc_abc128")
    assert excinfo.value.reason == "missing_dependency"
    assert "tracerag[ingest]" in excinfo.value.detail


def test_unsupported_capability_is_rejected(tmp_path: Path) -> None:
    pytest.importorskip("pdfplumber")
    path = tmp_path / "a.pdf"
    path.write_bytes(_minimal_pdf(["hello world"]))

    with pytest.raises(ParseError) as excinfo:
        parse_file(path, doc_id="doc_abc131", require=frozenset({"tables"}))
    assert excinfo.value.reason == "unsupported_capability"
    assert "docling" in excinfo.value.detail


def _minimal_pdf(lines: list[str], *, font_size: int = 12) -> bytes:
    """手搓一页 PDF：用 Helvetica 打几行字，xref 偏移在运行时算。"""
    text_ops = ["BT", f"/F1 {font_size} Tf", "72 700 Td"]
    for index, line in enumerate(lines):
        escaped = line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        if index:
            text_ops.append(f"0 -{font_size + 6} Td")
        text_ops.append(f"({escaped}) Tj")
    text_ops.append("ET")
    stream = "\n".join(text_ops).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref_at,
    )
    return bytes(out)


def test_real_pdf_parses_with_spaces(tmp_path: Path) -> None:
    pytest.importorskip("pdfplumber")
    path = tmp_path / "sample.pdf"
    path.write_bytes(_minimal_pdf(["Tracerag sample one", "Tracerag sample two"]))

    ir = parse_file(path, doc_id="doc_abc129")

    assert ir.source_mime == "application/pdf"
    assert ir.page_count == 1
    assert "Tracerag sample one" in ir.plain_text()
    assert "Traceragsample" not in ir.plain_text()
    assert ir.provenance.parser_id == "pdfplumber"


def test_pdf_without_text_layer_is_rejected(tmp_path: Path) -> None:
    pytest.importorskip("pdfplumber")
    path = tmp_path / "scanned.pdf"
    path.write_bytes(_minimal_pdf([]))

    with pytest.raises(ParseError) as excinfo:
        parse_file(path, doc_id="doc_abc130")
    assert excinfo.value.reason == "empty_text_layer"
    assert "OCR" in excinfo.value.detail
