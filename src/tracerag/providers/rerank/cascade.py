"""级联 rerank：本地小模型粗筛，云端大模型精排。"""

from __future__ import annotations

from tracerag.providers.rerank.base import Reranker


class CascadeReranker:
    """先粗排保留 ``coarse_keep`` 条，再精排并映射回原始下标。

    粗排只负责“别把候选漏光”，最终分数只取精排；两段分数不混合，
    避免本地 sigmoid 分数和云端 logits 不可比。
    """

    def __init__(
        self,
        coarse: Reranker,
        fine: Reranker,
        *,
        coarse_keep: int = 30,
    ) -> None:
        if coarse_keep < 1:
            raise ValueError("coarse_keep 必须 >= 1")
        self.coarse = coarse
        self.fine = fine
        self.coarse_keep = coarse_keep
        self.model_id = f"cascade({coarse.model_id}->{fine.model_id})"

    def rerank(
        self,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[tuple[int, float]]:
        if not documents:
            return []
        keep = min(self.coarse_keep, len(documents))
        coarse_ranked = self.coarse.rerank(query, documents, top_n=keep)
        if not coarse_ranked:
            return []

        # 防御性去重/越界检查：粗排 provider 必须返回原始下标。
        candidates: list[tuple[int, str]] = []
        seen: set[int] = set()
        for index, _score in coarse_ranked:
            if not 0 <= index < len(documents) or index in seen:
                continue
            seen.add(index)
            candidates.append((index, documents[index]))
            if len(candidates) >= keep:
                break
        if not candidates:
            return []

        fine_ranked = self.fine.rerank(
            query,
            [text for _, text in candidates],
            top_n=top_n,
        )
        ranked: list[tuple[int, float]] = []
        for fine_index, score in fine_ranked:
            if not 0 <= fine_index < len(candidates):
                raise ValueError(
                    f"精排返回下标 {fine_index} 越界（粗排候选 {len(candidates)} 条）"
                )
            ranked.append((candidates[fine_index][0], score))
        ranked.sort(key=lambda pair: pair[1], reverse=True)
        return ranked[:top_n] if top_n else ranked


__all__ = ["CascadeReranker"]
