from __future__ import annotations

import sys
from pathlib import Path

import pytest

from tracerag.ir.docx import structural_heading_level
from tracerag.ir.models import BlockType, Role
from tracerag.ir.parser import DOCX_SUFFIXES, SUPPORTED_SUFFIXES, ParseError, parse_file


def _make_docx(path: Path) -> None:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_heading("某某公司差旅管理制度", level=1)
    document.add_heading("第一章 总则", level=2)
    document.add_paragraph("第一条 为规范差旅费用管理，制定本制度。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "职级"
    table.cell(0, 1).text = "住宿标准"
    table.cell(1, 0).text = "总监"
    table.cell(1, 1).text = "800 元/晚"
    document.add_paragraph("第二条 超出标准部分自理。")
    document.save(str(path))


def test_docx_suffix_is_supported() -> None:
    assert ".docx" in SUPPORTED_SUFFIXES
    assert DOCX_SUFFIXES == {".docx"}


def test_docx_headings_table_and_order(tmp_path: Path) -> None:
    path = tmp_path / "制度.docx"
    _make_docx(path)

    ir = parse_file(path, doc_id="doc_docx1")

    blocks = ir.pages[0].blocks
    types = [b.type for b in blocks]
    assert types[0] is BlockType.TITLE and blocks[0].level == 1
    assert types[1] is BlockType.TITLE and blocks[1].level == 2
    # 表格与最后一段的顺序必须按文档顺序，而不是"所有正文之后再表格"
    assert types.index(BlockType.TABLE) < max(i for i, t in enumerate(types) if t is BlockType.TEXT)
    table = next(b for b in blocks if b.type is BlockType.TABLE)
    assert table.table == [["职级", "住宿标准"], ["总监", "800 元/晚"]]
    assert ir.provenance.parser_id == "python-docx"
    assert ir.page_count == 1
    # 页内 order 必须从 0 递增
    assert [b.order for b in blocks] == list(range(len(blocks)))


def test_docx_heading_style_variants(tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("第三章 职责", style="Heading 3")
    path = tmp_path / "h3.docx"
    document.save(str(path))

    ir = parse_file(path, doc_id="doc_docx2")

    assert ir.pages[0].blocks[0].level == 3


def test_empty_docx_is_rejected(tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    path = tmp_path / "empty.docx"
    document.save(str(path))

    with pytest.raises(ParseError) as excinfo:
        parse_file(path, doc_id="doc_docx3")
    assert excinfo.value.reason == "empty_text_layer"


def test_missing_dependency_reports_install_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "a.docx"
    path.write_bytes(b"PK\x03\x04")
    monkeypatch.setitem(sys.modules, "docx", None)

    with pytest.raises(ParseError) as excinfo:
        parse_file(path, doc_id="doc_docx4")
    assert excinfo.value.reason == "missing_dependency"
    assert "tracerag[ingest]" in excinfo.value.detail


def test_docx_table_block_has_body_role(tmp_path: Path) -> None:
    path = tmp_path / "t.docx"
    _make_docx(path)

    ir = parse_file(path, doc_id="doc_docx5")

    table = next(b for b in ir.pages[0].blocks if b.type is BlockType.TABLE)
    assert table.role is Role.BODY


def test_structural_heading_without_word_style() -> None:
    """真实文档里大量标题既不用 Heading 样式也不加粗（实测《刑法》1290 段全是 Normal）。"""
    assert structural_heading_level("第三编　附　则") == 1
    assert structural_heading_level("第一章　总　则") == 2
    assert structural_heading_level("第二节 犯罪的预备、未遂和中止") == 3


def test_structural_heading_rejects_sentences() -> None:
    assert structural_heading_level("第一章规定了适用范围，应严格执行。") is None
    assert structural_heading_level("本法自公布之日起施行") is None
    assert structural_heading_level("第一章" + "。" * 30) is None


def test_plain_paragraph_headings_become_titles(tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("第一编　总　则")
    document.add_paragraph("第一章　任务和基本原则")
    document.add_paragraph("第一条　为了惩罚犯罪，保护人民，制定本法。")
    path = tmp_path / "plain.docx"
    document.save(str(path))

    ir = parse_file(path, doc_id="doc_docx6")

    blocks = ir.pages[0].blocks
    assert blocks[0].type is BlockType.TITLE and blocks[0].level == 1
    assert blocks[1].type is BlockType.TITLE and blocks[1].level == 2
    assert blocks[2].type is BlockType.TEXT
