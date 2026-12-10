"""语料画像：统计与建议规则（纯函数为主，不依赖数据库）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tracerag.chunking import ChunkerConfig
from tracerag.ingestion.profile import (
    Recommendation,
    Summary,
    recommend,
    render,
    scan,
    summarize,
    to_payload,
)


def _default_chunking(rec: Recommendation) -> bool:
    return rec.chunking == {
        "target_tokens": 512,
        "max_tokens": 800,
        "overlap_tokens": 64,
        "parent_target_tokens": 1536,
    }


def test_recommend_defaults_are_neutral() -> None:
    rec = recommend(Summary(median_paragraph=200.0), current=ChunkerConfig())
    assert rec.parser == "auto"
    assert rec.ocr is False
    assert _default_chunking(rec)
    assert rec.warnings == []


def test_recommend_flags_scanned_pdfs() -> None:
    rec = recommend(
        Summary(pdf_docs=10, pdf_no_text=2, median_paragraph=200.0),
        current=ChunkerConfig(),
    )
    assert rec.ocr is True
    assert any("扫描件" in reason for reason in rec.reasons)


def test_recommend_switches_to_docling_when_tables_are_common() -> None:
    rec = recommend(
        Summary(pdf_docs=10, tables_docs=2, median_paragraph=200.0),
        current=ChunkerConfig(),
    )
    assert rec.parser == "docling"


def test_recommend_keeps_pdfplumber_when_tables_are_rare() -> None:
    rec = recommend(
        Summary(pdf_docs=100, tables_docs=3, median_paragraph=200.0),
        current=ChunkerConfig(),
    )
    assert rec.parser == "pdfplumber"


def test_recommend_enlarges_chunks_for_long_paragraphs() -> None:
    rec = recommend(Summary(median_paragraph=520.0), current=ChunkerConfig())
    assert rec.chunking == {
        "target_tokens": 768,
        "max_tokens": 1200,
        "overlap_tokens": 96,
        "parent_target_tokens": 2304,
    }


def test_recommend_shrinks_chunks_for_short_paragraphs() -> None:
    rec = recommend(Summary(median_paragraph=40.0), current=ChunkerConfig())
    assert rec.chunking == {
        "target_tokens": 384,
        "max_tokens": 640,
        "overlap_tokens": 48,
        "parent_target_tokens": 1152,
    }


def test_recommend_warns_about_structure_and_language() -> None:
    rec = recommend(
        Summary(
            median_paragraph=200.0,
            non_paginated=2,
            language="en",
            errors=1,
            by_suffix={".pdf": 3, ".doc": 1},
        ),
        current=ChunkerConfig(),
    )
    joined = " ".join(rec.warnings)
    assert "p.1" in joined
    assert "英文" in joined
    assert "读取失败" in joined
    assert ".doc" in joined


def test_scan_and_summarize_text_corpus(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("# 标题\n\n" + "中文段落。" * 40, encoding="utf-8")
    (tmp_path / "b.txt").write_text("English paragraph.\n\n" * 20, encoding="utf-8")

    profile = scan([tmp_path / "a.md", tmp_path / "b.txt"])
    summary = summarize(profile)

    assert summary.files == 2
    assert summary.by_suffix == {".md": 1, ".txt": 1}
    assert summary.non_paginated == 2
    assert summary.paginated == 0
    assert summary.median_paragraph is not None
    assert summary.language in {"mixed", "zh"}


def test_scan_reports_docx_without_pages(tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    path = tmp_path / "c.docx"
    document = docx.Document()
    document.add_heading("标题", level=1)
    document.add_paragraph("第一段")
    document.add_paragraph("第二段")
    document.save(str(path))

    profile = scan([path], deep=True)
    assert profile.docs and profile.docs[0].error is None
    assert profile.docs[0].pages is None
    assert profile.docs[0].chars > 0
    assert profile.docs[0].tables == 0


def test_scan_counts_unsupported_suffix(tmp_path: Path) -> None:
    path = tmp_path / "legacy.doc"
    path.write_bytes(b"not really a doc")

    profile = scan([path])
    assert profile.docs == []
    assert profile.unsupported == {".doc": 1}


def test_pdf_blocks_are_not_whole_page() -> None:
    from tracerag.ingestion.profile import _pdf_block_lengths

    text = "\n".join(["x" * 80] * 30)
    blocks = _pdf_block_lengths(text)
    assert len(blocks) > 1
    assert max(blocks) < 80 * 30


def test_render_and_payload_include_advice() -> None:
    profile = scan([])
    summary = summarize(profile)
    rec = recommend(summary, current=ChunkerConfig())
    text = render(profile, summary, rec)
    assert "建议" in text and "chunking" in text
    payload = to_payload(profile, summary, rec)
    assert payload["recommend"]["parser"] == "auto"
    assert payload["summary"]["files"] == 0
