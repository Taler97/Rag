"""docling 适配器：DoclingDocument → DocumentIR。

为什么单独一个解析器而不是替掉 pdfplumber：

- docling 带宽版面模型与表格结构识别，能处理双栏、表格、复杂版式，代价是
  torch（GB 级）与更慢的解析；
- pdfplumber 只读文本层，几十 MB、毫秒级，适合制度/报告这类单栏文档。

所以两者并存，由用户用 ``--parser`` 选。``capabilities`` 如实声明各自能做什么，
调用方可以用 ``--require tables`` 明确要求，不会被静默降级。

**状态**：已在 docling 2.157.0 + 两篇真实 arXiv 论文（16 页 / 21 页）上端到端验证。
CPU 上约 10 秒/页（首次运行还要下载版面模型），比 pdfplumber 慢一个数量级；
换来的是结构化表格（同一篇论文：pdfplumber 0 个，docling 9 个）。

验证时修掉三个真实缺陷，见 `_iter_items` 与 `to_document_ir` 里的注释：
多 prov 导致正文重复、正文/表格顺序错乱、页眉页脚丢失。
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version
from pathlib import Path
from typing import Any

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

#: docling 的能力集：文本层、分栏、结构化表格。
DOCLING_CAPABILITIES = frozenset({"text_layer", "columns", "tables"})

#: docling 的 DocItemLabel → (块类型, 角色, 标题层级)
_LABEL_MAP: dict[str, tuple[BlockType, Role, int | None]] = {
    "title": (BlockType.TITLE, Role.SECTION_HEADER, 1),
    "section_header": (BlockType.TITLE, Role.SECTION_HEADER, 2),
    "page_header": (BlockType.TEXT, Role.HEADER, None),
    "page_footer": (BlockType.TEXT, Role.FOOTER, None),
    "caption": (BlockType.TEXT, Role.CAPTION, None),
    "footnote": (BlockType.TEXT, Role.FOOTNOTE, None),
    "reference": (BlockType.TEXT, Role.REFERENCE, None),
    "code": (BlockType.TEXT, Role.CODE, None),
    "formula": (BlockType.TEXT, Role.FORMULA, None),
    "list_item": (BlockType.TEXT, Role.BODY, None),
}


def _label_name(item: Any) -> str:
    label = getattr(item, "label", "")
    value = getattr(label, "value", label)
    text = str(value).lower()
    return text.split(".")[-1] if "." in text else text


def _clamp(value: float) -> float:
    return min(max(value, 0.0), 1.0)


def _bbox_for(prov: Any, *, page_no: int, width: float, height: float) -> BBox | None:
    bbox = getattr(prov, "bbox", None)
    if bbox is None:
        return None
    try:
        left = float(bbox.l)
        right = float(bbox.r)
        top_or_top = float(bbox.t)
        bottom = float(bbox.b)
    except (AttributeError, TypeError, ValueError):
        return None

    origin = str(getattr(bbox, "coord_origin", "")).lower()
    high, low = max(top_or_top, bottom), min(top_or_top, bottom)
    if "bottom" in origin:
        # 左下原点：y 从页底往上，需要翻成自上而下
        y0 = (height - high) / height
        y1 = (height - low) / height
    else:
        y0 = low / height
        y1 = high / height

    x0 = _clamp(left / width)
    x1 = _clamp(right / width)
    y0 = _clamp(y0)
    y1 = _clamp(y1)
    if x1 <= x0:
        x1 = min(x0 + 1e-4, 1.0)
        x0 = max(x1 - 1e-4, 0.0)
    if y1 <= y0:
        y1 = min(y0 + 1e-4, 1.0)
        y0 = max(y1 - 1e-4, 0.0)
    return BBox(page=page_no, x0=x0, y0=y0, x1=x1, y1=y1)


def _table_rows(item: Any) -> list[list[str]]:
    """尽力取出表格二维文本；取不到就返回空（调用方跳过该表）。"""
    data = getattr(item, "data", None)
    grid = getattr(data, "grid", None) or []
    rows: list[list[str]] = []
    for row in grid:
        cells = [str(getattr(cell, "text", "") or "").strip() for cell in row]
        if any(cells):
            rows.append(cells)
    return rows


def _page_size(doc: Any, page_no: int) -> tuple[float, float]:
    pages = getattr(doc, "pages", None) or {}
    page = pages.get(page_no) if hasattr(pages, "get") else None
    size = getattr(page, "size", None)
    width = float(getattr(size, "width", 0.0) or 0.0) or 595.0
    height = float(getattr(size, "height", 0.0) or 0.0) or 842.0
    return width, height


def _iter_items(doc: Any):
    """按**阅读顺序**遍历文档项。

    ``iterate_items()`` 会把正文、表格、图片按版面顺序串起来；退化为
    ``texts + tables`` 时顺序会变成"先所有正文再所有表格"，切块会跳页。
    """
    iterator = getattr(doc, "iterate_items", None)
    if callable(iterator):
        for entry in iterator():
            yield entry[0] if isinstance(entry, tuple) else entry
        return
    yield from getattr(doc, "texts", None) or []
    yield from getattr(doc, "tables", None) or []


def to_document_ir(doc: Any, *, doc_id: str, parser_version: str = "") -> DocumentIR:
    """把 DoclingDocument 映射成 DocumentIR；纯函数，便于用假对象测试。"""
    pages = getattr(doc, "pages", None) or {}

    page_numbers = {int(number) for number in pages} if hasattr(pages, "keys") else set()
    items = list(_iter_items(doc))
    for item in items:
        for prov in getattr(item, "prov", None) or []:
            number = getattr(prov, "page_no", None)
            if isinstance(number, int) and number > 0:
                page_numbers.add(number)
    page_count = max(page_numbers) if page_numbers else 1

    buckets: dict[int, list[Block]] = {number: [] for number in range(1, page_count + 1)}
    for item in items:
        # 一项只建**一个**块：docling 的一个段落可能带多条 prov（跨栏/跨页），
        # 按 prov 各建一块会把同一段正文复制 2~4 份（实测 chars 从 55k 涨到 98k）。
        provs = getattr(item, "prov", None) or []
        if not provs:
            continue
        prov = provs[0]
        page_no = int(getattr(prov, "page_no", 0) or 0)
        if page_no not in buckets:
            continue
        width, height = _page_size(doc, page_no)
        bbox = _bbox_for(prov, page_no=page_no, width=width, height=height)
        bucket = buckets[page_no]

        rows = _table_rows(item)
        if rows:
            bucket.append(
                Block(
                    id=f"p{page_no}-b{len(bucket) + 1:04d}",
                    type=BlockType.TABLE,
                    order=len(bucket),
                    role=Role.BODY,
                    table=rows,
                    bbox=bbox,
                )
            )
            continue

        content = str(getattr(item, "text", "") or "").strip()
        if not content:
            continue  # 图片没有文本，跳过（asset 落盘未实现）
        block_type, role, level = _LABEL_MAP.get(
            _label_name(item), (BlockType.TEXT, Role.BODY, None)
        )
        bucket.append(
            Block(
                id=f"p{page_no}-b{len(bucket) + 1:04d}",
                type=block_type,
                order=len(bucket),
                role=role,
                level=level if block_type is BlockType.TITLE else None,
                content=content,
                bbox=bbox,
            )
        )

    # iterate_items() 不返回页眉页脚（它们是版式家具），但它们对"排除页码/刊头"
    # 这件事仍然有用：切块器会跳过 HEADER/FOOTER，保留它们只是为了让 IR 可追溯。
    yielded = {id(item) for item in items}
    for item in getattr(doc, "texts", None) or []:
        if id(item) in yielded:
            continue
        if _label_name(item) not in {"page_header", "page_footer"}:
            continue
        provs = getattr(item, "prov", None) or []
        content = str(getattr(item, "text", "") or "").strip()
        if not provs or not content:
            continue
        page_no = int(getattr(provs[0], "page_no", 0) or 0)
        if page_no not in buckets:
            continue
        width, height = _page_size(doc, page_no)
        block_type, role, _level = _LABEL_MAP[_label_name(item)]
        bucket = buckets[page_no]
        bucket.append(
            Block(
                id=f"p{page_no}-b{len(bucket) + 1:04d}",
                type=block_type,
                order=len(bucket),
                role=role,
                content=content,
                bbox=_bbox_for(provs[0], page_no=page_no, width=width, height=height),
            )
        )

    if not any(buckets.values()):
        raise ParseError(
            "empty_text_layer",
            "docling 未解析出任何文本；若为扫描件请确认已启用 OCR",
        )

    built_pages: list[Page] = []
    for number in range(1, page_count + 1):
        width, height = _page_size(doc, number)
        built_pages.append(
            Page(no=number, width=width, height=height, blocks=buckets.get(number, []))
        )

    return DocumentIR(
        ir_version=IR_VERSION,
        doc_id=doc_id,
        source_mime="application/pdf",
        page_count=page_count,
        pages=built_pages,
        provenance=Provenance(
            parser_id="docling",
            parser_version=parser_version,
            ir_version=IR_VERSION,
        ),
    )


class DoclingParser:
    """docling 实现；缺依赖时报 ``missing_dependency``。"""

    parser_id = "docling"
    capabilities = DOCLING_CAPABILITIES

    def __init__(self, *, ocr: bool = False, ocr_lang: tuple[str, ...] = ("ch",)) -> None:
        try:
            self.parser_version = _package_version("docling")
        except PackageNotFoundError:  # pragma: no cover - 依赖缺失路径
            self.parser_version = ""
        self.ocr = ocr
        self.ocr_lang = ocr_lang
        if ocr:
            self.parser_id = "docling+ocr"
            self.capabilities = DOCLING_CAPABILITIES | frozenset({"ocr"})

    def _converter(self):
        from docling.document_converter import DocumentConverter

        if not self.ocr:
            return DocumentConverter()
        try:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
            from docling.document_converter import PdfFormatOption
        except ImportError as exc:  # pragma: no cover - 版本差异
            raise ParseError(
                "missing_dependency",
                "当前 docling 版本不支持内置 OCR 配置；请升级 docling。",
            ) from exc
        options = PdfPipelineOptions()
        options.do_ocr = True
        options.ocr_options = RapidOcrOptions(lang=list(self.ocr_lang))
        return DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
        )

    def parse(self, path: Path, *, doc_id: str) -> DocumentIR:
        try:
            from docling.document_converter import DocumentConverter  # noqa: F401
        except ImportError as exc:
            raise ParseError(
                "missing_dependency",
                "docling 解析器需要额外依赖：pip install \"tracerag[docling]\"",
            ) from exc

        try:
            result = self._converter().convert(str(path))
        except Exception as exc:  # noqa: BLE001 - 第三方异常类型不稳定
            raise ParseError("parse_failed", f"{path.name}: {exc}") from exc

        document = getattr(result, "document", None)
        if document is None:
            raise ParseError("parse_failed", f"{path.name}: docling 未返回 document")
        return to_document_ir(
            document, doc_id=doc_id, parser_version=self.parser_version
        )


__all__ = ["DOCLING_CAPABILITIES", "DoclingParser", "to_document_ir"]
