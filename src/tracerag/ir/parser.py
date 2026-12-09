"""解析器端口：文件 → DocumentIR。

设计约束（与 ``providers/*/base.py`` 同风格）：

- 业务层只依赖 :class:`Parser` 这个 Protocol，具体解析器按需懒加载；
- 解析失败统一抛 :class:`ParseError`，带稳定的 ``reason``，便于 CLI 汇总与测试断言；
- 缺失可选依赖时抛 ``missing_dependency``，由调用方翻译成安装提示；
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from tracerag.ir.models import (
    IR_VERSION,
    Block,
    BlockType,
    DocumentIR,
    Page,
    Provenance,
    Role,
)

#: 纯文本解析器处理的扩展名。
TEXT_SUFFIXES = {".txt", ".md", ".markdown"}
#: 需要 PDF 解析器的扩展名。
PDF_SUFFIXES = {".pdf"}


class ParseError(RuntimeError):
    """解析失败的统一异常；``reason`` 是稳定标识，``detail`` 面向人。"""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


class Parser(Protocol):
    parser_id: str
    parser_version: str

    def parse(self, path: Path, *, doc_id: str) -> DocumentIR: ...


def _paragraphs(text: str) -> list[str]:
    """按空行切段，保留行内换行（法律/制度条文常靠换行分项）。"""
    blocks: list[str] = []
    current: list[str] = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            if current:
                blocks.append("\n".join(current).strip())
                current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current).strip())
    return [block for block in blocks if block]


class PlainTextParser:
    """``.txt`` / ``.md``：零依赖，page 恒为 1。

    Markdown 的 ``#`` 标题映射为 ``TITLE`` 块并带上层级，让切分能拿到章节路径；
    其余行一律 ``BODY``。没有分页信息，因此 ``bbox`` 留空（契约允许）。
    """

    parser_id = "plaintext"
    parser_version = "1"

    def parse(self, path: Path, *, doc_id: str) -> DocumentIR:
        raw = path.read_bytes()
        if not raw.strip():
            raise ParseError("empty_file", f"{path.name} 是空文件")
        text = self._decode(raw, path)
        paragraphs = _paragraphs(text)
        if not paragraphs:
            raise ParseError("empty_text_layer", f"{path.name} 没有任何可索引的文本")

        blocks: list[Block] = []
        for order, paragraph in enumerate(paragraphs):
            level = self._heading_level(paragraph)
            if level is not None:
                blocks.append(
                    Block(
                        id=f"b{order + 1:04d}",
                        type=BlockType.TITLE,
                        order=order,
                        role=Role.SECTION_HEADER,
                        level=level,
                        content=paragraph.lstrip("#").strip(),
                    )
                )
            else:
                blocks.append(
                    Block(
                        id=f"b{order + 1:04d}",
                        type=BlockType.TEXT,
                        order=order,
                        role=Role.BODY,
                        content=paragraph,
                    )
                )

        return DocumentIR(
            ir_version=IR_VERSION,
            doc_id=doc_id,
            source_mime=(
                "text/markdown"
                if path.suffix.lower() in {".md", ".markdown"}
                else "text/plain"
            ),
            page_count=1,
            # A4 尺寸占位：纯文本没有版面，但契约要求 page 尺寸为正数。
            pages=[Page(no=1, width=595.0, height=842.0, blocks=blocks)],
            provenance=Provenance(
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                ir_version=IR_VERSION,
            ),
        )

    @staticmethod
    def _decode(raw: bytes, path: Path) -> str:
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise ParseError("decode_failed", f"{path.name} 不是 UTF-8 也不是 GB18030")

    @staticmethod
    def _heading_level(paragraph: str) -> int | None:
        if not paragraph.startswith("#"):
            return None
        hashes = len(paragraph) - len(paragraph.lstrip("#"))
        if hashes > 6 or not paragraph[hashes:].startswith(" "):
            return None
        return hashes


def validate_doc_id(doc_id: str) -> str:
    """``documents.doc_id`` 是 varchar(64)；解析前先卡住，避免落库时才报错。"""
    if not doc_id or len(doc_id) > 64:
        raise ValueError(f"doc_id 长度非法: {doc_id!r}")
    return doc_id


def parse_file(path: Path, *, doc_id: str, parser: str = "auto") -> DocumentIR:
    """按扩展名分派解析器。

    ``parser`` 可选 ``auto`` / ``text`` / ``pdf``，用于在扩展名不可信时强制指定。
    """
    validate_doc_id(doc_id)
    suffix = path.suffix.lower()

    if parser == "text" or (parser == "auto" and suffix in TEXT_SUFFIXES):
        return PlainTextParser().parse(path, doc_id=doc_id)

    if parser == "pdf" or (parser == "auto" and suffix in PDF_SUFFIXES):
        # 懒加载：没装 extra 的用户不该因为 import 失败而用不了其他命令。
        from tracerag.ir.pdf import PdfParser

        return PdfParser().parse(path, doc_id=doc_id)

    raise ParseError(
        "unsupported_type",
        f"不支持的文件类型 {suffix or '(无扩展名)'}；支持 {sorted(TEXT_SUFFIXES | PDF_SUFFIXES)}",
    )


__all__ = [
    "PDF_SUFFIXES",
    "TEXT_SUFFIXES",
    "ParseError",
    "Parser",
    "PlainTextParser",
    "parse_file",
    "validate_doc_id",
]
