"""Document IR：解析插件与下游之间唯一的契约。

设计边界见 ADR-0001 / ADR-0002：
- core 只放检索真正消费的字段，不放版式属性；
- 无法映射的内容走 `extension`，必须带文本兜底；
- 坐标统一归一化到 [0, 1]，引用定位依赖它；
- 原始解析产物不在这里，`raw_ref` 只是指针。
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

IR_VERSION = "1.0"


class BlockType(StrEnum):
    """core 只认这四类块，其余一律走 extension。"""

    TEXT = "text"
    TITLE = "title"
    TABLE = "table"
    FIGURE = "figure"
    EXTENSION = "extension"


class Role(StrEnum):
    """块在文档中的语义角色（枚举见 ADR-0002 §9）。

    只描述“这是什么”，不描述“该怎么索引”。
    """

    BODY = "body"
    SECTION_HEADER = "section_header"
    CAPTION = "caption"
    FOOTNOTE = "footnote"
    HEADER = "header"
    FOOTER = "footer"
    REFERENCE = "reference"
    CODE = "code"
    FORMULA = "formula"
    SIDEBAR = "sidebar"


class BBox(BaseModel):
    """归一化坐标：左上 (x0, y0)、右下 (x1, y1)，取值 0~1。"""

    model_config = ConfigDict(frozen=True)

    page: int = Field(ge=1, description="页码，从 1 开始")
    x0: float = Field(ge=0.0, le=1.0)
    y0: float = Field(ge=0.0, le=1.0)
    x1: float = Field(ge=0.0, le=1.0)
    y1: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_order(self) -> BBox:
        if self.x0 >= self.x1 or self.y0 >= self.y1:
            raise ValueError(f"bbox 坐标非法: {self.model_dump()}")
        return self


class Extension(BaseModel):
    """无法映射为 core 类型时的逃生口。

    `namespace` 由插件自行命名（如 `docling.layout`），同一种扩展
    在真实文档中出现第三次才考虑提升为一等公民。
    """

    namespace: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)


class Block(BaseModel):
    """文档中的一个内容块。"""

    id: str = Field(min_length=1)
    type: BlockType
    order: int = Field(ge=0, description="页内阅读顺序，从 0 递增")
    role: Role = Role.BODY
    level: int | None = Field(default=None, ge=1, le=6, description="仅 title：标题层级")
    content: str | None = Field(default=None, description="text / title / formula 的文本")
    table: list[list[str]] | None = Field(default=None, description="二维行列，非 markdown")
    asset_ref: str | None = Field(default=None, description="图片等二进制资源的存储引用")
    bbox: BBox | None = None
    extension: Extension | None = None
    raw_ref: str | None = Field(default=None, description="指向解析原始输出的指针，用于回填")

    @model_validator(mode="after")
    def _check_type_payload(self) -> Block:
        if self.type is BlockType.TITLE and self.level is None:
            raise ValueError(f"title 块必须带 level: {self.id}")
        if self.type is BlockType.TABLE and not self.table:
            raise ValueError(f"table 块必须带 table 行列: {self.id}")
        if self.type is BlockType.FIGURE and not self.asset_ref:
            raise ValueError(f"figure 块必须带 asset_ref: {self.id}")
        if self.type is BlockType.EXTENSION and not self.extension:
            raise ValueError(f"extension 块必须带 namespace: {self.id}")
        if self.type in (BlockType.TEXT, BlockType.TITLE, BlockType.EXTENSION):
            if self.content is None:
                raise ValueError(f"{self.type} 块必须有 content 文本兜底: {self.id}")
        return self


class Page(BaseModel):
    no: int = Field(ge=1)
    width: float = Field(gt=0, description="原始页面宽度，仅用于渲染与调试")
    height: float = Field(gt=0)
    blocks: list[Block] = Field(default_factory=list)


class Provenance(BaseModel):
    """可归因信息：换插件后能定位是谁产出的。"""

    parser_id: str
    parser_version: str
    ir_version: str = IR_VERSION
    parsed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    raw_key: str | None = Field(default=None, description="原始解析输出的对象存储 key")
    llm_assisted: bool = Field(default=False, description="是否经 LLM 兜底修正，不计入主指标")


class DocumentIR(BaseModel):
    """一份文档的完整中间表示。"""

    ir_version: str = IR_VERSION
    doc_id: str = Field(min_length=1)
    doc_version: int = Field(default=1, ge=1)
    source_mime: str
    page_count: int = Field(ge=1)
    pages: list[Page]
    provenance: Provenance

    @model_validator(mode="after")
    def _check_pages(self) -> DocumentIR:
        if len(self.pages) != self.page_count:
            raise ValueError(f"page_count={self.page_count} 与实际页数 {len(self.pages)} 不一致")
        for page in self.pages:
            if page.no > self.page_count:
                raise ValueError(f"页码越界: {page.no}")
            ids = [b.id for b in page.blocks]
            if len(ids) != len(set(ids)):
                raise ValueError(f"第 {page.no} 页存在重复 block id")
            orders = [b.order for b in page.blocks]
            if orders != sorted(orders):
                raise ValueError(f"第 {page.no} 页阅读顺序乱序: {orders}")
        return self

    def iter_blocks(self) -> Iterator[tuple[Page, Block]]:
        """按页、按阅读顺序遍历所有块。"""
        for page in sorted(self.pages, key=lambda p: p.no):
            for block in sorted(page.blocks, key=lambda b: b.order):
                yield page, block

    def plain_text(self) -> str:
        """拼接全文，仅用于统计字符量与自检，不用于索引。"""
        parts: list[str] = []
        for _, block in self.iter_blocks():
            if block.content:
                parts.append(block.content)
            elif block.table:
                parts.extend(" ".join(row) for row in block.table)
        return "\n".join(parts)


__all__ = [
    "IR_VERSION",
    "BBox",
    "Block",
    "BlockType",
    "DocumentIR",
    "Extension",
    "Page",
    "Provenance",
    "Role",
]
