"""PDF 解析器：pdfplumber → DocumentIR（文本层）。

范围与取舍：

- 只处理**有文本层**的 PDF。扫描件（纯图片）会明确报 ``empty_text_layer``，不做静默空文档；
- 双栏版面按栏间空白切分，左右栏不再交错；全宽元素（标题、摘要、跨栏表格）单独成流；
- 页眉页脚按"跨页重复 + 落在页边距"识别，降级为 ``Role.HEADER/FOOTER``
  （切块器会跳过这两个角色，但 IR 里仍保留，便于追溯）；
- 结构化表格（``BlockType.TABLE``）留给 docling 适配器，这里表格文字按正文行保留。

分组逻辑拆成纯函数，便于在没有真实 PDF 的环境里测试。
"""

from __future__ import annotations

import math
import re
from collections import Counter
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

#: 行间距超过行高的这个比例时断开为新的块。
_BLOCK_GAP_RATIO = 1.8
#: 大于正文字号这个倍数的行视为标题。
_TITLE_SIZE_RATIO = 1.15
#: 标题最大长度（字符）；过长的"大字号"通常是封面或页眉。
_TITLE_MAX_CHARS = 160
#: 栏间空白的最小宽度（页宽比例），低于此值不认为是分栏。
_MIN_GUTTER_RATIO = 0.02
#: 判定双栏所需的"可切行"比例。
_GUTTER_LINE_RATIO = 0.3
#: 页边距占比：块完全落在上下这个范围内才可能是页眉页脚。
_MARGIN_RATIO = 0.12

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_DIGITS_RE = re.compile(r"\d+")

#: 本解析器能提供的能力，供 ``--require`` 校验。
PDFPLUMBER_CAPABILITIES = frozenset({"text_layer", "columns"})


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
    #: 行内原始词，分栏时需要按 x 切开；手工构造 Line 时可为空。
    words: tuple[Word, ...] = ()

    @property
    def height(self) -> float:
        return max(self.bottom - self.top, 1e-6)


def _is_cjk(char: str) -> bool:
    return bool(char) and bool(_CJK_RE.match(char))


def _join_words(words: list[Word]) -> str:
    """拼接一行文本：非 CJK 相邻补空格，CJK 之间不补。

    不能靠词距阈值判断：pdfplumber 的词框很紧，英文词距常常小于
    ``0.25×字号``（甚至为负），按阈值补空格会把 "This is the" 粘成
    "Thisisthe"。所以除 CJK 与连字符断词外，一律补空格。
    """
    parts: list[str] = []
    for index, word in enumerate(words):
        if index:
            previous = words[index - 1]
            needs_space = not (
                _is_cjk(previous.text[-1:]) or _is_cjk(word.text[:1])
            )
            # 连字符结尾说明是断词（"exam-" + "ple"），不再补空格
            if needs_space and not previous.text.endswith("-"):
                parts.append(" ")
        parts.append(word.text)
    return "".join(parts).strip()


def _line_from_words(words: list[Word]) -> Line:
    ordered = sorted(words, key=lambda item: item.x0)
    return Line(
        text=_join_words(ordered),
        x0=min(item.x0 for item in ordered),
        top=min(item.top for item in ordered),
        x1=max(item.x1 for item in ordered),
        bottom=max(item.bottom for item in ordered),
        size=max(item.size for item in ordered),
        words=tuple(ordered),
    )


def group_lines(words: list[Word]) -> list[Line]:
    """把同一基线上的词聚成行。"""
    if not words:
        return []

    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda item: (item.top, item.x0)):
        placed = False
        for row in rows:
            overlap = min(row[-1].bottom, word.bottom) - max(row[0].top, word.top)
            threshold = 0.5 * min(row[0].height, word.height)
            if overlap > threshold:
                row.append(word)
                placed = True
                break
        if not placed:
            rows.append([word])

    lines = [_line_from_words(row) for row in rows]
    return sorted((line for line in lines if line.text), key=lambda item: (item.top, item.x0))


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


def split_blocks(lines: list[Line], *, body_size: float | None = None) -> list[list[Line]]:
    """按垂直间距切块；标题行自成一个块。

    ``body_size`` 由调用方传入**整页**的正文字号：分栏后每个流的字号集合
    不完整（标题独占全宽流），各自算会把标题当成正文。
    """
    if body_size is None:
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


def _min_gutter(page_width: float) -> float:
    return max(6.0, page_width * _MIN_GUTTER_RATIO)


def detect_gutter(lines: list[Line], page_width: float) -> float | None:
    """检测栏间空白位置；单栏页返回 None。

    判据：足够多的行在页面中部存在一个足够宽的词间空白，且这些空白的
    中心位置集中。全宽标题会横跨栏间，因此不会贡献空白——这正好让它
    不参与判定，也不会被误切。
    """
    min_gap = _min_gutter(page_width)
    candidates = [line for line in lines if len(line.words) >= 2]
    if len(candidates) < 4:
        return None

    centers: list[float] = []
    for line in candidates:
        best_gap = 0.0
        best_center = 0.0
        for left, right in zip(line.words, line.words[1:], strict=False):
            gap = right.x0 - left.x1
            if gap < min_gap:
                continue
            center = (left.x1 + right.x0) / 2
            if not (0.15 * page_width < center < 0.85 * page_width):
                continue
            if gap > best_gap:
                best_gap, best_center = gap, center
        if best_gap:
            centers.append(best_center)

    if len(centers) < max(3, math.ceil(len(candidates) * _GUTTER_LINE_RATIO)):
        return None
    centers.sort()
    return centers[len(centers) // 2]


def split_at_gutter(
    lines: list[Line], gutter: float, page_width: float
) -> tuple[list[Line], list[Line], list[Line]]:
    """按栏间空白把行分成 全宽 / 左栏 / 右栏 三个流。"""
    min_gap = _min_gutter(page_width)
    full: list[Line] = []
    left: list[Line] = []
    right: list[Line] = []

    for line in lines:
        split_index = 0
        for index, (lhs, rhs) in enumerate(
            zip(line.words, line.words[1:], strict=False), start=1
        ):
            gap = rhs.x0 - lhs.x1
            if gap >= min_gap and lhs.x1 <= gutter <= rhs.x0:
                split_index = index
                break
        if not split_index:
            full.append(line)
            continue
        left.append(_line_from_words(list(line.words[:split_index])))
        right.append(_line_from_words(list(line.words[split_index:])))
    return full, left, right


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


def _blocks_from_stream(
    lines: list[Line],
    *,
    page_no: int,
    width: float,
    height: float,
    start_order: int,
    body_size: float,
) -> list[Block]:
    blocks: list[Block] = []
    for group in split_blocks(lines, body_size=body_size):
        text = "\n".join(line.text for line in group).strip()
        if not text:
            continue
        order = start_order + len(blocks)
        first = group[0]
        level = _title_level(first.size, body_size)
        single = len(group) == 1
        x0, x1 = _normalize(
            min(line.x0 for line in group), max(line.x1 for line in group), width
        )
        # PDF 的 top 从上往下增长，按页面高度归一化后保持视觉坐标。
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


def blocks_for_page(lines: list[Line], *, page_no: int, width: float, height: float) -> list[Block]:
    """把一页的行转成块；双栏页按 全宽 → 左栏 → 右栏 的顺序输出。"""
    gutter = detect_gutter(lines, width)
    if gutter is None:
        streams = [lines]
    else:
        full, left, right = split_at_gutter(lines, gutter, width)
        # 左栏整体先于右栏：阅读顺序比"按 y 交错"更接近人在读论文，
        # 也让切块不在两栏之间来回跳。全宽元素（标题/摘要）排在最前。
        streams = [full, left, right]

    blocks: list[Block] = []
    page_body_size = _body_size(lines)
    for stream in streams:
        if not stream:
            continue
        blocks.extend(
            _blocks_from_stream(
                stream,
                page_no=page_no,
                width=width,
                height=height,
                start_order=len(blocks),
                body_size=page_body_size,
            )
        )
    return blocks


def _normalize_margin_text(text: str) -> str:
    """页眉页脚比较键：数字归一化，忽略行内差异（如页码）。"""
    collapsed = " ".join(text.split())
    return _DIGITS_RE.sub("#", collapsed)[:120]


def demote_repeated_margins(pages: list[Page]) -> int:
    """把跨页重复且落在页边距的块降级为 HEADER / FOOTER，返回降级块数。

    只在 3 页以上生效：短文档里的重复行更可能是正文。
    """
    if len(pages) < 3:
        return 0

    threshold = max(2, math.ceil(len(pages) * 0.5))
    counts: Counter[str] = Counter()
    for page in pages:
        seen: set[str] = set()
        for block in page.blocks:
            if block.bbox is None:
                continue
            in_margin = block.bbox.y1 <= _MARGIN_RATIO or block.bbox.y0 >= 1 - _MARGIN_RATIO
            if not in_margin:
                continue
            key = _normalize_margin_text(block.content or "")
            if key and key not in seen:
                seen.add(key)
                counts[key] += 1

    repeated = {key for key, count in counts.items() if count >= threshold}
    if not repeated:
        return 0

    demoted = 0
    for page in pages:
        for block in page.blocks:
            if block.bbox is None or block.role in (Role.HEADER, Role.FOOTER):
                continue
            key = _normalize_margin_text(block.content or "")
            if key not in repeated:
                continue
            block.role = Role.HEADER if block.bbox.y1 <= _MARGIN_RATIO else Role.FOOTER
            demoted += 1
    return demoted


class PdfParser:
    """pdfplumber 实现；导入失败时抛 ``missing_dependency``。"""

    parser_id = "pdfplumber"
    parser_version = "2"
    capabilities = PDFPLUMBER_CAPABILITIES

    def __init__(
        self,
        *,
        ocr: bool = False,
        ocr_engine: object | None = None,
        ocr_scale: float = 2.0,
    ) -> None:
        """``ocr=True`` 时，对**没有文本层的页面**补一次 OCR。

        只补空页：有文本层的页面仍走 pdfplumber（更快更准），
        避免 OCR 把本来正确的文字覆盖成识别错误。
        """
        self.ocr = ocr
        self._ocr_engine = ocr_engine
        self.ocr_scale = ocr_scale
        if ocr:
            self.parser_id = "pdfplumber+ocr"
            self.capabilities = PDFPLUMBER_CAPABILITIES | frozenset({"ocr"})

    @property
    def ocr_engine(self):
        if self._ocr_engine is None:
            from tracerag.ir.ocr import build_ocr_engine

            self._ocr_engine = build_ocr_engine("rapidocr")
        return self._ocr_engine

    def _ocr_page(self, path: Path, page_no: int) -> str:
        try:
            import numpy as np
            import pypdfium2 as pdfium
        except ImportError as exc:  # pragma: no cover - 依赖缺失路径
            raise ParseError(
                "missing_dependency",
                'OCR 需要 pypdfium2 与 rapidocr：pip install "tracerag[ocr]"',
            ) from exc
        with pdfium.PdfDocument(str(path)) as doc:
            page = doc[page_no - 1]
            image = page.render(scale=self.ocr_scale).to_pil()
        array = np.asarray(image)
        bgr = (
            np.ascontiguousarray(array[:, :, ::-1])
            if array.ndim == 3 and array.shape[2] >= 3
            else array
        )
        return self.ocr_engine.recognize(bgr)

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
                    width = float(page.width or 0.0) or 595.0
                    height = float(page.height or 0.0) or 842.0
                    if not lines and self.ocr:
                        # 扫描件：整页当一张图识别，落成一个 TEXT 块（bbox 取整页）
                        ocr_text = self._ocr_page(path, number)
                        if ocr_text.strip():
                            pages.append(
                                Page(
                                    no=number,
                                    width=width,
                                    height=height,
                                    blocks=[
                                        Block(
                                            id=f"p{number}-b0001",
                                            type=BlockType.TEXT,
                                            order=0,
                                            role=Role.BODY,
                                            content=ocr_text.strip(),
                                            bbox=BBox(
                                                page=number, x0=0.0, y0=0.0, x1=1.0, y1=1.0
                                            ),
                                        )
                                    ],
                                )
                            )
                            continue
                    pages.append(
                        Page(
                            no=number,
                            width=width,
                            height=height,
                            blocks=blocks_for_page(
                                lines, page_no=number, width=width, height=height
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
                f"{path.name} 没有文本层（可能是扫描件）。"
                "扫描件请加 --ocr（本地 RapidOCR），或改用 --parser docling --ocr。",
            )

        demote_repeated_margins(pages)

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
    "PDFPLUMBER_CAPABILITIES",
    "Line",
    "PdfParser",
    "Word",
    "blocks_for_page",
    "demote_repeated_margins",
    "detect_gutter",
    "group_lines",
    "split_at_gutter",
    "split_blocks",
]
