from __future__ import annotations

from pathlib import Path

import pytest

from tracerag.ir.ocr import (
    OCR_PROVIDERS,
    CloudOcrEngine,
    OcrError,
    build_ocr_engine,
)
from tracerag.ir.parser import ParseError, parse_file


class _FakeEngine:
    """不加载任何模型：模拟识别出一行字。"""

    name = "fake"
    sends_data_offsite = False

    def __init__(self, text: str = "识别出来的扫描件正文") -> None:
        self.text = text
        self.calls = 0

    def recognize(self, image):  # noqa: ANN001
        self.calls += 1
        return self.text


def test_ocr_providers_are_declared() -> None:
    assert set(OCR_PROVIDERS) == {"rapidocr", "cloud"}
    assert "rapidocr" in OCR_PROVIDERS["rapidocr"].lower()


def test_cloud_engine_refuses_until_configured() -> None:
    with pytest.raises(OcrError) as excinfo:
        build_ocr_engine("cloud")
    assert "尚未实现" in str(excinfo.value)
    # 云 OCR 必须自己声明"数据出域"，供上层提示
    assert CloudOcrEngine.sends_data_offsite is True


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(OcrError):
        build_ocr_engine("tesseract")


def test_pdf_parser_declares_ocr_capability() -> None:
    from tracerag.ir.pdf import PdfParser

    plain = PdfParser()
    with_ocr = PdfParser(ocr=True, ocr_engine=_FakeEngine())

    assert "ocr" not in plain.capabilities
    assert "ocr" in with_ocr.capabilities
    assert with_ocr.parser_id == "pdfplumber+ocr"


def test_scanned_pdf_without_ocr_still_fails(tmp_path: Path) -> None:
    pytest.importorskip("pdfplumber")
    path = tmp_path / "scan.pdf"
    path.write_bytes(_blank_pdf())

    with pytest.raises(ParseError) as excinfo:
        parse_file(path, doc_id="doc_ocr1")
    assert excinfo.value.reason == "empty_text_layer"
    assert "--ocr" in excinfo.value.detail


def test_scanned_pdf_with_engine_produces_text(tmp_path: Path) -> None:
    pytest.importorskip("pdfplumber")
    pytest.importorskip("pypdfium2")
    path = tmp_path / "scan.pdf"
    path.write_bytes(_blank_pdf())
    engine = _FakeEngine("甲烷控排新政倒逼低浓度瓦斯利用提速")

    # parse_file 会自己构造真实引擎；这里直接验证 PdfParser 的 OCR 分支
    from tracerag.ir.pdf import PdfParser

    ir = PdfParser(ocr=True, ocr_engine=engine).parse(path, doc_id="doc_ocr2")
    assert engine.calls == 1
    assert "甲烷控排" in ir.plain_text()
    assert ir.provenance.parser_id == "pdfplumber+ocr"


def _blank_pdf() -> bytes:
    """一页没有任何文字的 PDF（模拟扫描件：只有图像层）。"""
    content = b"q 1 0 0 1 0 0 cm Q"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << >> >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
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
