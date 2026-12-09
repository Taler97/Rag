"""上下文组装：去重、预算、引用编号。"""

from __future__ import annotations

from dataclasses import dataclass

from tracerag.chunking import estimate_tokens
from tracerag.core.contracts import Citation, Evidence


@dataclass(frozen=True)
class AssembledContext:
    text: str
    citations: list[Citation]
    evidence: list[Evidence]
    truncated: bool


def _score(item: Evidence) -> float:
    if item.rerank_score is not None:
        return item.rerank_score
    if item.rrf_score is not None:
        return item.rrf_score
    return item.vec_score or 0.0


def assemble(
    evidence: list[Evidence],
    *,
    budget_tokens: int = 6000,
    max_items: int = 8,
    min_items: int = 3,
) -> AssembledContext:
    ranked = sorted(evidence, key=_score, reverse=True)
    seen: set[str] = set()
    unique: list[Evidence] = []
    for item in ranked:
        key = item.parent_id or item.chunk_id
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)

    blocks: list[str] = []
    citations: list[Citation] = []
    used: list[Evidence] = []
    total = 0
    truncated = False

    for item in unique:
        if len(used) >= max_items:
            truncated = True
            break
        body = (item.parent_text or item.text).strip()
        if not body:
            continue
        cost = estimate_tokens(body)
        if total + cost > budget_tokens and len(used) >= min_items:
            truncated = True
            break
        index = len(used) + 1
        section = " > ".join(item.section_path) or "(无章节)"
        blocks.append(
            f"[{index}] 来源：{section}｜页：{item.page_from}-{item.page_to}\n{body}"
        )
        citations.append(
            Citation(
                index=index,
                chunk_id=item.chunk_id,
                doc_id=item.doc_id,
                page_from=item.page_from,
                page_to=item.page_to,
                section_path=list(item.section_path),
            )
        )
        used.append(item)
        total += cost

    return AssembledContext(
        text="\n\n".join(blocks),
        citations=citations,
        evidence=used,
        truncated=truncated,
    )


__all__ = ["AssembledContext", "assemble"]
