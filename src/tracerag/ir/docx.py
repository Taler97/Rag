"""Word（.docx）解析器：python-docx → DocumentIR。

企业制度、合同模板、法务文档大量是 Word，而这一类比 PDF 干净得多：
标题带样式、表格是真表格、不需要版面推断。所以这里直接读结构，不做版面猜测。

映射规则：

- 段落样式 ``Heading N`` / ``标题 N`` → ``TITLE`` + 层级 N；其余段落 → ``TEXT``；
- 表格 → ``TABLE``（二维行列，原样保留），空行跳过；
- 图片、页眉页脚、批注不处理（图片没有资产落盘能力，页眉页脚对问答是噪声）；
- docx 没有"页"的概念 → ``page_count=1``，页面尺寸取 A4 占位（契约要求为正数）。

阅读顺序用 ``document.element.body`` 的子元素顺序还原：python-docx 的
``paragraphs`` 与 ``tables`` 是两个独立集合，分开取会把表格全排到正文后面。
"""

from __future__ import annotations

import re
from pathlib import Path

from tracerag.ir.models import (
    IR_VERSION,
    Block,
    BlockType,
    DocumentIR,
    Page,
    Provenance,
    Role,
)
from tracerag.ir.parser import ParseError

DOCX_CAPABILITIES = frozenset({"text_layer", "tables"})

#: 兼容英文与中文 Word 的标题样式名。
_HEADING_RE = re.compile(r"^(?:Heading|标题)\s*([1-6])$", re.IGNORECASE)


def _heading_level(style_name: str) -> int | None:
    match = _HEADING_RE.match((style_name or "").strip())
    return int(match.group(1)) if match else None


class DocxParser:
    """python-docx 实现；缺依赖时报 ``missing_dependency``。"""

    parser_id = "python-docx"
    parser_version = "1"
    capabilities = DOCX_CAPABILITIES

    def parse(self, path: Path, *, doc_id: str) -> DocumentIR:
        try:
            import docx
            from docx.table import Table
            from docx.text.paragraph import Paragraph
        except ImportError as exc:  # pragma: no cover - 依赖缺失路径
            raise ParseError(
                "missing_dependency",
                'Word 解析需要 python-docx：pip install "tracerag[ingest]"',
            ) from exc

        try:
            document = docx.Document(str(path))
        except Exception as exc:  # noqa: BLE001 - 第三方异常类型不稳定
            raise ParseError("parse_failed", f"{path.name}: {exc}") from exc

        blocks: list[Block] = []

        def add(block_type: BlockType, *, text: str | None = None, **extra: object) -> None:
            order = len(blocks)
            blocks.append(
                Block(
                    id=f"p1-b{order + 1:04d}",
                    type=block_type,
                    order=order,
                    content=text,
                    **extra,  # type: ignore[arg-type]
                )
            )

        for child in document.element.body.iterchildren():
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                paragraph = Paragraph(child, document)
                text = (paragraph.text or "").strip()
                if not text:
                    continue
                level = _heading_level(paragraph.style.name if paragraph.style else "")
                if level is not None:
                    add(
                        BlockType.TITLE,
                        text=text,
                        role=Role.SECTION_HEADER,
                        level=level,
                    )
                else:
                    add(BlockType.TEXT, text=text, role=Role.BODY)
            elif tag == "tbl":
                table = Table(child, document)
                rows: list[list[str]] = []
                for row in table.rows:
                    cells = [(cell.text or "").strip() for cell in row.cells]
                    if any(cells):
                        rows.append(cells)
                if rows:
                    add(BlockType.TABLE, table=rows, role=Role.BODY)

        if not blocks:
            raise ParseError(
                "empty_text_layer",
                f"{path.name} 里没有可索引的正文（只有图片或空段落？）",
            )

        return DocumentIR(
            ir_version=IR_VERSION,
            doc_id=doc_id,
            source_mime=(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
            page_count=1,
            pages=[Page(no=1, width=595.0, height=842.0, blocks=blocks)],
            provenance=Provenance(
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                ir_version=IR_VERSION,
            ),
        )


__all__ = ["DOCX_CAPABILITIES", "DocxParser"]
