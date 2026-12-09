"""切分产出的数据结构。

chunk 是"可检索单元"，属于下游概念，不放进 IR（见 ADR-0002 §9.1）。
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ChunkType(StrEnum):
    TEXT = "text"
    TABLE = "table"
    FIGURE = "figure"


class Chunk(BaseModel):
    chunk_id: str
    doc_id: str
    doc_version: int = 1
    index: int = Field(ge=0, description="文档内序号，按阅读顺序")
    type: ChunkType
    text: str = Field(description="用于 embedding 的文本，表格已渲染为 markdown")
    section_path: list[str] = Field(
        default_factory=list, description="标题路径，如 ['3 选型', '3.2 密封']"
    )
    page_from: int
    page_to: int
    # 页内字符区间（仅单页块）；跨页块为 None。与 ADR-0005 的 locator 同一定义。
    char_start: int | None = None
    char_end: int | None = None
    block_ids: list[str] = Field(default_factory=list)
    token_count: int = Field(ge=1)
    is_parent: bool = False
    parent_id: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict, description="bbox / asset_ref 等定位信息")


__all__ = ["Chunk", "ChunkType"]
