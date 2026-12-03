"""冷变更升级建议：热参数到顶后，明确指出需要哪类 campaign。"""

from __future__ import annotations

from dataclasses import dataclass

from tracerag.core.config import Settings


@dataclass(frozen=True)
class Campaign:
    kind: str
    reason: str
    evidence_count: int


def recommend_campaigns(
    failures: list[dict[str, object]],
    settings: Settings,
    *,
    min_count: int = 5,
) -> list[Campaign]:
    counts: dict[tuple[str, str], int] = {}
    for item in failures:
        key = (str(item.get("stage", "")), str(item.get("subtype", "")))
        counts[key] = counts.get(key, 0) + 1
    campaigns: list[Campaign] = []

    retrieval_failures = sum(
        count
        for (stage, subtype), count in counts.items()
        if stage == "retrieval" and subtype.startswith("gold_not")
    )
    if (
        retrieval_failures >= min_count
        and settings.retrieval.recall_k >= 150
        and settings.retrieval.ef_search >= 256
    ):
        campaigns.append(
            Campaign(
                "chunk/parser",
                "recall_k/ef_search 已到上限，gold_not_* 仍高；先检查切分/解析，而不是继续加召回",
                retrieval_failures,
            )
        )

    contamination = counts.get(("generation", "context_contamination"), 0)
    if contamination >= min_count:
        campaigns.append(
            Campaign(
                "chunk/parent",
                "金标证据可答对、混入上下文后答错；检查父块拼接、去重与冲突",
                contamination,
            )
        )

    generation_failures = counts.get(("generation", "gold_context_failed"), 0)
    if generation_failures >= min_count:
        campaigns.append(
            Campaign(
                "generation",
                "金标上下文仍答错；检查 prompt / 生成模型，而不是检索参数",
                generation_failures,
            )
        )
    return campaigns


__all__ = ["Campaign", "recommend_campaigns"]
