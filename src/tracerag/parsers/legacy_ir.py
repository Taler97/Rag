"""旧项目 IR JSON 读取器。

M1 先用已经解析好的 33 份 IR 复现基线，避免在 2C 服务器上重跑 Docling；
M1.5 再接真实 PDF → Docling 解析。
"""

from __future__ import annotations

from pathlib import Path

from tracerag.ir.models import DocumentIR


def load_ir(path: str | Path) -> DocumentIR:
    return DocumentIR.model_validate_json(Path(path).read_text(encoding="utf-8"))


__all__ = ["load_ir"]
