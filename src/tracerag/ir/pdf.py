"""PDF 解析器：pdfplumber → DocumentIR（文本层）。

范围与取舍：

- 只处理**有文本层**的 PDF。扫描件（纯图片）会明确报 ``empty_text_layer``，不做静默空文档；
- 版面信息只用于分组与标题识别，表格暂按普通正文行落 ``TEXT``（内容不丢，只是没有结构化），
  结构化表格留给后续 docling 适配器；
- 坐标统一归一化到 ``[0, 1]``（见 ``ir/models.py`` 的契约），页码从 1 开始。

分组逻辑拆成纯函数，便于在没有真实 PDF 的环境里测试。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from tracerag.ir.models import (
    IR_VERSION,
    BBox,
    Block,
    BlockType,
    DocumentIR,
    Page,
    Provenance,
    Role,
)
from tracerag.ir.parser import ParseError

#: 同一行判定的垂直重叠比例。
_LINE_OVERLAP_RATIO = 0.5
#: 单词间距超过字号的这个比例时插入空格。
_SPACE_RATIO = 0.25
#: 行间距超过行高的这个比例时断开为新的块。
_BLOCK_GAP_RATIO = 1.8
#: 大于正文字号这个倍数的行视为标题。
_TITLE_SIZE_RATIO = 1.15
#: 标题最大长度（字符）；过长的"大字号"通常是封面或页眉。
_TITLE_MAX_CHARS = 160


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    size: float

    @property
    def height(self) -> float:
        return max(self.bottom - self.top, 1e-6)


@dataclass(frozen=True)
class Line:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    size: float

    @property
    def height(self) -> float:
        return max(self.bottom - self.top, 1e-6)


def group_lines(words: list[Word]) -> list[Line]:
    """把同一基线上的词聚成行，并按 x 排序拼接。"""
    if not words:
        return []

    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda item: (item.top, item.x0)):
        placed = False
        for row in rows:
            overlap = min(row[-1].bottom, word.bottom) - max(row[0].top, word.top)
            threshold = _LINE_OVERLAP_RATIO * min(row[0].height, word.height)
            if overlap > threshold:
                row.append(word)
                placed = True
                break
        if not placed:
            rows.append([word])

    lines: list[Line] = []
    for row in rows:
        ordered = sorted(row, key=lambda item: item.x0)
        parts: list[str] = []
        for index, word in enumerate(ordered):
            if index:
                gap = word.x0 - ordered[index - 1].x1
                if gap > _SPACE_RATIO * max(word.size, 1.0):
                    parts.append(" ")
            parts.append(word.text)
        text = "".join(parts).strip()
        if not text:
            continue
        lines.append(
            Line(
                text=text,
                x0=min(item.x0 for item in ordered),
                top=min(item.top for item in ordered),
                x1=max(item.x1 for item in ordered),
                bottom=max(item.bottom for item in ordered),
                size=max(item.size for item in ordered),
            )
        )
    return sorted(lines, key=lambda item: (item.top, item.x0))


def _body_size(lines: list[Line]) -> float:
    """按**字符数**取正文主字号。

    中位数会被少数大字号标题带偏（两行文档里标题占了一半权重），
    因此用"承载字符最多的字号"作为正文，同票取较小者。
    """
    weights: dict[float, int] = {}
    for line in lines:
        if line.size <= 0:
            continue
        key = round(line.size * 2) / 2
        weights[key] = weights.get(key, 0) + max(len(line.text), 1)
    if not weights:
        return 0.0
    return min(weights, key=lambda size: (-weights[size], size))


def _title_level(size: float, body_size: float) -> int | None:
    if body_size <= 0 or size < body_size * _TITLE_SIZE_RATIO:
        return None
    ratio = size / body_size
    if ratio >= 1.6:
        return 1
    if ratio >= 1.35:
        return 2
    return 3


def split_blocks(lines: list[Line]) -> list[list[Line]]:
    """按垂直间距切块；标题行自成一个块。"""
    body_size = _body_size(lines)
    blocks: list[list[Line]] = []
    current: list[Line] = []
    previous: Line | None = None

    for line in lines:
        is_title = (
            _title_level(line.size, body_size) is not None
            and len(line.text) <= _TITLE_MAX_CHARS
        )
        if is_title:
            if current:
                blocks.append(current)
                current = []
            blocks.append([line])
            previous = line
            continue
        if previous is not None:
            gap = line.top - previous.bottom
            if gap > _BLOCK_GAP_RATIO * max(previous.height, line.height):
                if current:
                    blocks.append(current)
                current = []
        current.append(line)
        previous = line
    if current:
        blocks.append(current)
    return blocks


def _normalize(low: float, high: float, extent: float) -> tuple[float, float]:
    """把点坐标归一化到 [0, 1]，并保证区间非退化。"""
    if extent <= 0:
        return 0.0, 1.0
    start = min(max(low / extent, 0.0), 1.0)
    end = min(max(high / extent, 0.0), 1.0)
    if end <= start:
        end = min(start + 1e-4, 1.0)
        start = max(end - 1e-4, 0.0)
    return start, end


def blocks_for_page(
    lines: list[Line], *, page_no: int, width: float, height: float
) -> list[Block]:
    body_size = _body_size(lines)
    blocks: list[Block] = []
    for order, group in enumerate(split_blocks(lines)):
        text = "\n".join(line.text for line in group).strip()
        if not text:
            continue
        first = group[0]
        level = _title_level(first.size, body_size)
        single = len(group) == 1
        x0, x1 = _normalize(
            min(line.x0 for line in group), max(line.x1 for line in group), width
        )
        # PDF 的 top 从上往下增长，这里直接按页面高度归一化，保持视觉坐标。
        y0, y1 = _normalize(
            min(line.top for line in group), max(line.bottom for line in group), height
        )
        bbox = BBox(page=page_no, x0=x0, y0=y0, x1=x1, y1=y1)
        if level is not None and single and len(text) <= _TITLE_MAX_CHARS:
            blocks.append(
                Block(
                    id=f"p{page_no}-b{order + 1:04d}",
                    type=BlockType.TITLE,
                    order=order,
                    role=Role.SECTION_HEADER,
                    level=level,
                    content=text,
                    bbox=bbox,
                )
            )
        else:
            blocks.append(
                Block(
                    id=f"p{page_no}-b{order + 1:04d}",
                    type=BlockType.TEXT,
                    order=order,
                    role=Role.BODY,
                    content=text,
                    bbox=bbox,
                )
            )
    return blocks


class PdfParser:
    """pdfplumber 实现；导入失败时抛 ``missing_dependency``。"""

    parser_id = "pdfplumber"
    parser_version = "1"

    def parse(self, path: Path, *, doc_id: str) -> DocumentIR:
        try:
            import pdfplumber
        except ImportError as exc:  # pragma: no cover - 依赖缺失路径
            raise ParseError(
                "missing_dependency",
                "PDF 解析需要 pdfplumber：pip install \"tracerag[ingest]\"",
            ) from exc

        pages: list[Page] = []
        try:
            with pdfplumber.open(str(path)) as pdf:
                for number, page in enumerate(pdf.pages, start=1):
                    words = [
                        Word(
                            text=str(item.get("text", "")),
                            x0=float(item.get("x0", 0.0)),
                            top=float(item.get("top", 0.0)),
                            x1=float(item.get("x1", 0.0)),
                            bottom=float(item.get("bottom", 0.0)),
                            size=float(item.get("size", 0.0) or 0.0),
                        )
                        for item in page.extract_words(extra_attrs=["size"])
                        if str(item.get("text", "")).strip()
                    ]
                    lines = group_lines(words)
                    width = float(page.width or 0.0)
                    height = float(page.height or 0.0)
                    pages.append(
                        Page(
                            no=number,
                            width=width if width > 0 else 595.0,
                            height=height if height > 0 else 842.0,
                            blocks=blocks_for_page(
                                lines,
                                page_no=number,
                                width=width if width > 0 else 595.0,
                                height=height if height > 0 else 842.0,
                            ),
                        )
                    )
        except ParseError:
            raise
        except Exception as exc:  # noqa: BLE001 - 第三方解析器的异常类型不稳定
            raise ParseError("parse_failed", f"{path.name}: {exc}") from exc

        if not pages:
            raise ParseError("empty_text_layer", f"{path.name} 没有可读页面")
        if not any(page.blocks for page in pages):
            raise ParseError(
                "empty_text_layer",
                f"{path.name} 没有文本层（可能是扫描件；当前版本不支持 OCR）",
            )

        return DocumentIR(
            ir_version=IR_VERSION,
            doc_id=doc_id,
            source_mime="application/pdf",
            page_count=len(pages),
            pages=pages,
            provenance=Provenance(
                parser_id=self.parser_id,
                parser_version=self.parser_version,
                ir_version=IR_VERSION,
            ),
        )


__all__ = [
    "Line",
    "PdfParser",
    "Word",
    "blocks_for_page",
    "group_lines",
    "split_blocks",
]
