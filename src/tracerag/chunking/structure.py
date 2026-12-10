"""结构切分：从 IR 生成 chunk。

策略（ADR-0003 §10.4）：
1. 按标题层级划分 section，标题本身进入所属 section，用于给 chunk 提供上下文；
2. 表格与图片整块保留，不与正文混切；
3. 纯文本按目标长度聚合，超出上限按句子边界拆；
4. section 文本过长时额外生成 parent chunk，检索命中子块后可回带父块。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from tracerag.chunking.models import Chunk, ChunkType
from tracerag.ir.models import Block, BlockType, DocumentIR, Page, Role

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_SENTENCE_RE = re.compile(r"(?<=[。！？；!?;\n])")

#: 切分算法版本。算法或默认参数变化时必须递增，用于判断哪批 chunk 由哪套规则产出。
CHUNKER_VERSION = "structure-v1"


@dataclass(frozen=True)
class ChunkerConfig:
    target_tokens: int = 512
    max_tokens: int = 800
    overlap_tokens: int = 64
    parent_target_tokens: int = 1536

    def __post_init__(self) -> None:
        if self.target_tokens > self.max_tokens:
            raise ValueError("target_tokens 不能大于 max_tokens")
        if self.overlap_tokens >= self.target_tokens:
            raise ValueError("overlap_tokens 必须小于 target_tokens")


def chunker_params(cfg: ChunkerConfig) -> dict[str, int]:
    """把切分参数固化成可落库的形式，便于回溯与重放。"""
    return {
        "target_tokens": cfg.target_tokens,
        "max_tokens": cfg.max_tokens,
        "overlap_tokens": cfg.overlap_tokens,
        "parent_target_tokens": cfg.parent_target_tokens,
    }


def chunker_version_for(cfg: ChunkerConfig) -> str:
    """算法版本 + 参数摘要。

    只含算法版本的话，改 ``target_tokens`` 会产出新 chunk 却沿用旧 ``index_version``，
    蓝绿与 trace 都无法区分两套切分；把参数摘要折进版本号即可。
    """
    payload = json.dumps(chunker_params(cfg), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:8]
    return f"{CHUNKER_VERSION}-{digest}"


def estimate_tokens(text: str) -> int:
    """中英混排的粗略 token 估算：CJK 按 1 字 1 token，其余按 4 字符 1 token。

    不引入分词器，避免与具体 embedding 模型耦合；估算误差在 ±30% 内，
    对切分长度控制足够。
    """
    if not text or not text.strip():
        return 0
    cjk = len(_CJK_RE.findall(text))
    other = len(text) - cjk
    return max(1, cjk + other // 4)


@dataclass
class _Unit:
    type: ChunkType
    text: str
    block_ids: list[str]
    page_from: int
    page_to: int
    bboxes: list[dict[str, Any]]
    asset_ref: str | None = None
    # 页内字符区间（相对“去掉页眉页脚后的页面文本”），用于 qrels locator 映射。
    char_spans: list[dict[str, int]] = field(default_factory=list)

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


def render_table(table: list[list[str]]) -> str:
    """二维表格 → markdown，仅用于 embedding；维度语义保留在 IR 中。"""
    if not table:
        return ""
    width = max(len(row) for row in table)
    rows = [row + [""] * (width - len(row)) for row in table]
    header = "| " + " | ".join(c.strip() for c in rows[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(width)) + " |"
    body = ["| " + " | ".join(c.strip() for c in row) + " |" for row in rows[1:]]
    return "\n".join([header, sep, *body])


def _block_text(block: Block) -> str:
    if block.content:
        return block.content.strip()
    if block.table:
        return render_table(block.table)
    return ""


def _bbox_of(block: Block) -> dict[str, Any] | None:
    if block.bbox is None:
        return None
    return block.bbox.model_dump()


def _page_offsets(doc: DocumentIR) -> dict[tuple[int, str], tuple[int, int]]:
    """为每个 block 计算它在所属页面文本中的字符区间。

    页面文本的定义与 ``_group_sections`` 一致：按阅读顺序、用换行连接、
    丢弃页眉页脚。qrels 的 page/char_start/char_end 必须按同一规则生成。
    """
    offsets: dict[tuple[int, str], tuple[int, int]] = {}
    for page in sorted(doc.pages, key=lambda item: item.no):
        cursor = 0
        first = True
        for block in sorted(page.blocks, key=lambda item: item.order):
            if block.role in (Role.HEADER, Role.FOOTER):
                continue
            text = _block_text(block)
            if not text.strip():
                continue
            if not first:
                cursor += 1  # 页面文本用 "\n" 连接 block
            start = cursor
            end = start + len(text)
            offsets[(page.no, block.id)] = (start, end)
            cursor = end
            first = False
    return offsets


def _spans_for_blocks(
    blocks: list[tuple[Page, Block]],
    offsets: dict[tuple[int, str], tuple[int, int]],
) -> list[dict[str, int]]:
    spans: dict[tuple[int, int, int], dict[str, int]] = {}
    for page, block in blocks:
        span = offsets.get((page.no, block.id))
        if span is None:
            continue
        start, end = span
        spans[(page.no, start, end)] = {"page": page.no, "start": start, "end": end}
    return list(spans.values())


def _group_sections(doc: DocumentIR) -> list[tuple[list[str], list[tuple[Page, Block]]]]:
    """按标题层级划分 section；页眉页脚直接丢弃（它们只污染检索）。"""
    sections: list[tuple[list[str], list[tuple[Page, Block]]]] = []
    stack: list[tuple[int, str]] = []
    path: list[str] = []
    current: list[tuple[Page, Block]] = []

    for page, block in doc.iter_blocks():
        if block.role in (Role.HEADER, Role.FOOTER):
            continue
        if block.type is BlockType.TITLE:
            if current:
                sections.append((path, current))
                current = []
            level = block.level or 1
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, (block.content or "").strip()))
            path = [title for _, title in stack]
        current.append((page, block))

    if current:
        sections.append((path, current))
    return sections


def _append_text(buf: list[tuple[Page, Block]], page: Page, block: Block) -> None:
    buf.append((page, block))


def _flush_text(
    buf: list[tuple[Page, Block]],
    units: list[_Unit],
    cfg: ChunkerConfig,
    offsets: dict[tuple[int, str], tuple[int, int]],
) -> None:
    if not buf:
        return
    text = "\n".join(t for t in (_block_text(b) for _, b in buf) if t)
    pages = [p.no for p, _ in buf]
    block_ids = [b.id for _, b in buf]
    bboxes = [bb for bb in (_bbox_of(b) for _, b in buf) if bb]
    char_spans = _spans_for_blocks(buf, offsets)
    buf.clear()
    if not text.strip():
        return
    for piece in _split_by_sentences(text, cfg.max_tokens):
        units.append(
            _Unit(
                type=ChunkType.TEXT,
                text=piece,
                block_ids=block_ids,
                page_from=min(pages),
                page_to=max(pages),
                bboxes=bboxes,
                char_spans=char_spans,
            )
        )


def _split_by_sentences(text: str, max_tokens: int) -> list[str]:
    if estimate_tokens(text) <= max_tokens:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_RE.split(text):
        if not sentence:
            continue
        candidate = current + sentence
        if current and estimate_tokens(candidate) > max_tokens:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current.strip():
        pieces.append(current)
    return pieces


def _build_units(
    blocks: list[tuple[Page, Block]],
    cfg: ChunkerConfig,
    offsets: dict[tuple[int, str], tuple[int, int]],
) -> list[_Unit]:
    units: list[_Unit] = []
    buf: list[tuple[Page, Block]] = []

    for page, block in blocks:
        if block.type is BlockType.TABLE:
            _flush_text(buf, units, cfg, offsets)
            units.append(
                _Unit(
                    type=ChunkType.TABLE,
                    text=_block_text(block),
                    block_ids=[block.id],
                    page_from=page.no,
                    page_to=page.no,
                    bboxes=[bb for bb in [_bbox_of(block)] if bb],
                    char_spans=_spans_for_blocks([(page, block)], offsets),
                )
            )
            continue

        if block.type is BlockType.FIGURE:
            _flush_text(buf, units, cfg, offsets)
            units.append(
                _Unit(
                    type=ChunkType.FIGURE,
                    text=_block_text(block),
                    block_ids=[block.id],
                    page_from=page.no,
                    page_to=page.no,
                    bboxes=[bb for bb in [_bbox_of(block)] if bb],
                    asset_ref=block.asset_ref,
                    char_spans=_spans_for_blocks([(page, block)], offsets),
                )
            )
            continue

        # 图注合并到前一个图片块，避免 caption 与图分离
        if block.role is Role.CAPTION and units and units[-1].type is ChunkType.FIGURE:
            last = units[-1]
            caption = _block_text(block)
            last.text = f"{last.text}\n{caption}".strip()
            last.block_ids.append(block.id)
            for span in _spans_for_blocks([(page, block)], offsets):
                if span not in last.char_spans:
                    last.char_spans.append(span)
            continue

        _append_text(buf, page, block)
        if estimate_tokens("\n".join(_block_text(b) for _, b in buf)) >= cfg.target_tokens:
            _flush_text(buf, units, cfg, offsets)

    _flush_text(buf, units, cfg, offsets)
    return [u for u in units if u.text.strip()]


def _tail_tokens(text: str, n: int) -> str:
    """取文本尾部约 n 个 token，用于 chunk 间重叠。"""
    if n <= 0 or not text:
        return ""
    chars = text[-n * 4 :]
    while chars and estimate_tokens(chars) > n:
        chars = chars[1:]
    return chars


def _truncate_tokens(text: str, n: int) -> str:
    if estimate_tokens(text) <= n:
        return text
    chars = text[: n * 4]
    while chars and estimate_tokens(chars) > n:
        chars = chars[:-1]
    return chars


def truncate_tokens(text: str, n: int) -> str:
    """公开版 token 截断，供判定层/上下文预算复用。"""
    return _truncate_tokens(text, n)


def _single_page_span(unit: _Unit) -> tuple[int | None, int | None]:
    """单页块返回 (start, end)，跨页块返回 (None, None)。"""
    spans = [span for span in unit.char_spans if span.get("page")]
    if not spans:
        return None, None
    pages = {int(span["page"]) for span in spans}
    if len(pages) != 1:
        return None, None
    return min(int(s["start"]) for s in spans), max(int(s["end"]) for s in spans)


def chunk_document(doc: DocumentIR, cfg: ChunkerConfig | None = None) -> list[Chunk]:
    cfg = cfg or ChunkerConfig()
    chunks: list[Chunk] = []
    cursor = 0
    offsets = _page_offsets(doc)

    def _next_id() -> str:
        nonlocal cursor
        cid = f"{doc.doc_id}:v{doc.doc_version}:{cursor:05d}"
        cursor += 1
        return cid

    for path, blocks in _group_sections(doc):
        units = _build_units(blocks, cfg, offsets)
        if not units:
            continue

        total_tokens = sum(u.tokens for u in units)
        parent: Chunk | None = None
        if total_tokens > cfg.target_tokens:
            parent_text = _truncate_tokens(
                "\n\n".join(u.text for u in units), cfg.parent_target_tokens
            )
            parent = Chunk(
                chunk_id=_next_id(),
                doc_id=doc.doc_id,
                doc_version=doc.doc_version,
                index=len(chunks),
                type=ChunkType.TEXT,
                text=parent_text,
                section_path=path,
                page_from=min(u.page_from for u in units),
                page_to=max(u.page_to for u in units),
                block_ids=[bid for u in units for bid in u.block_ids],
                token_count=estimate_tokens(parent_text),
                is_parent=True,
                meta={
                    "kind": "section_parent",
                    "char_spans": [span for unit in units for span in unit.char_spans],
                },
            )
            chunks.append(parent)

        prev_text = ""
        for unit in units:
            text = unit.text.strip()
            if not text:
                continue
            if unit.type is ChunkType.TEXT and prev_text:
                overlap = _tail_tokens(prev_text, cfg.overlap_tokens)
                if overlap and not text.startswith(overlap):
                    text = f"{overlap}\n{text}"
            meta: dict[str, Any] = {"bboxes": unit.bboxes, "char_spans": unit.char_spans}
            if unit.asset_ref:
                meta["asset_ref"] = unit.asset_ref
            # 单页块才有唯一的页内区间；跨页块留 None（见 migrations/0011）
            char_start, char_end = _single_page_span(unit)
            chunk = Chunk(
                chunk_id=_next_id(),
                doc_id=doc.doc_id,
                doc_version=doc.doc_version,
                index=len(chunks),
                type=unit.type,
                text=text,
                section_path=path,
                page_from=unit.page_from,
                page_to=unit.page_to,
                char_start=char_start,
                char_end=char_end,
                block_ids=unit.block_ids,
                token_count=estimate_tokens(text),
                is_parent=False,
                parent_id=parent.chunk_id if parent else None,
                meta=meta,
            )
            chunks.append(chunk)
            if unit.type is ChunkType.TEXT:
                prev_text = text

    return chunks


__all__ = [
    "CHUNKER_VERSION",
    "ChunkerConfig",
    "chunk_document",
    "chunker_params",
    "chunker_version_for",
    "estimate_tokens",
    "render_table",
]
