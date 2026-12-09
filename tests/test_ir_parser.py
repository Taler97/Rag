from __future__ import annotations

from pathlib import Path

import pytest

from tracerag.ir.models import BlockType
from tracerag.ir.parser import ParseError, PlainTextParser, parse_file, validate_doc_id


def test_markdown_headings_become_titles(tmp_path: Path) -> None:
    path = tmp_path / "制度.md"
    path.write_text(
        "# 总则\n\n第一条 本制度适用于全体职工。\n\n## 第二章 适用范围\n\n正文内容。\n",
        encoding="utf-8",
    )

    ir = PlainTextParser().parse(path, doc_id="doc_abc123")

    assert ir.page_count == 1
    assert ir.provenance.parser_id == "plaintext"
    blocks = ir.pages[0].blocks
    assert blocks[0].type is BlockType.TITLE
    assert blocks[0].level == 1
    assert blocks[0].content == "总则"
    assert any(block.type is BlockType.TITLE and block.level == 2 for block in blocks)
    assert any(
        block.type is BlockType.TEXT and "第一条" in (block.content or "")
        for block in blocks
    )
    # 契约要求：页内 order 从 0 递增
    assert [block.order for block in blocks] == list(range(len(blocks)))


def test_gb18030_fallback(tmp_path: Path) -> None:
    path = tmp_path / "gbk.txt"
    # 这段文字不是合法 UTF-8，只能走 GB18030 分支
    path.write_bytes("甲烷控排新政倒逼低浓度瓦斯利用提速。".encode("gb18030"))

    ir = PlainTextParser().parse(path, doc_id="doc_abc124")

    assert "甲烷控排" in ir.plain_text()


def test_empty_file_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.txt"
    path.write_text("   \n\n", encoding="utf-8")

    with pytest.raises(ParseError) as excinfo:
        PlainTextParser().parse(path, doc_id="doc_abc125")
    assert excinfo.value.reason == "empty_file"


def test_unsupported_suffix_reports_reason(tmp_path: Path) -> None:
    # .docx 已支持；这里用真正不支持的旧格式与富文本
    path = tmp_path / "a.doc"
    path.write_bytes(b"\xd0\xcf\x11\xe0")

    with pytest.raises(ParseError) as excinfo:
        parse_file(path, doc_id="doc_abc126")
    assert excinfo.value.reason == "unsupported_type"


def test_parse_file_dispatches_markdown(tmp_path: Path) -> None:
    path = tmp_path / "note.md"
    path.write_text("正文一段。\n", encoding="utf-8")

    ir = parse_file(path, doc_id="doc_abc127")

    assert ir.source_mime == "text/markdown"
    assert ir.pages[0].blocks[0].type is BlockType.TEXT


@pytest.mark.parametrize("doc_id", ["", "x" * 65])
def test_doc_id_length_is_checked(doc_id: str) -> None:
    with pytest.raises(ValueError):
        validate_doc_id(doc_id)
