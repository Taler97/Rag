"""上下文冲突过滤：同一断言出现不同取值时，按本次检索内的支持票数裁决。

只处理规则层能识别的近重复冲突（数字/实体/否定替换）；断言键由"差异片段
掩码"得到，因此只有表述几乎相同、仅取值不同的片段才会被放进同一组投票。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

from tracerag.analysis.consistency import PairResult, is_conflict, normalize, pair_relation

_MASK = "¤"


@dataclass(frozen=True)
class ClaimVariant:
    text: str
    indices: tuple[int, ...]


@dataclass(frozen=True)
class ClaimGroup:
    key: str
    relation: str
    variants: tuple[ClaimVariant, ...]
    winner: int | None
    status: str  # resolved / tie


@dataclass(frozen=True)
class ConflictResolution:
    keep: list[int]
    dropped: list[int]
    groups: list[ClaimGroup]


def _masked_key(left: str, right: str, result: PairResult) -> str:
    masked: list[str] = []
    for text in (left, right):
        norm = normalize(text)
        for diff in result.differences:
            for side in diff:
                if side:
                    norm = norm.replace(side, _MASK)
        masked.append(norm)
    return "|".join(sorted(masked))


def find_claim_groups(
    texts: list[str], *, min_similarity: float = 0.8
) -> list[ClaimGroup]:
    conflicts: dict[str, tuple[set[int], str]] = {}
    for i, j in combinations(range(len(texts)), 2):
        result = pair_relation(texts[i], texts[j])
        if not is_conflict(result) or result.similarity < min_similarity:
            continue
        key = _masked_key(texts[i], texts[j], result)
        members, _ = conflicts.setdefault(key, (set(), result.relation.value))
        members.update((i, j))

    groups: list[ClaimGroup] = []
    for key, (members, relation) in conflicts.items():
        buckets: dict[str, list[int]] = {}
        for index in sorted(members):
            buckets.setdefault(normalize(texts[index]), []).append(index)
        variants = tuple(
            ClaimVariant(text=value, indices=tuple(indices))
            for value, indices in sorted(
                buckets.items(), key=lambda kv: (-len(kv[1]), kv[0])
            )
        )
        counts = [len(variant.indices) for variant in variants]
        winner = None
        status = "tie"
        if len(variants) >= 2 and counts[0] > max(counts[1:]):
            winner = 0
            status = "resolved"
        groups.append(
            ClaimGroup(
                key=key,
                relation=relation,
                variants=variants,
                winner=winner,
                status=status,
            )
        )
    return groups


def resolve_conflicts(
    texts: list[str],
    *,
    min_similarity: float = 0.8,
    min_votes: int = 1,
) -> ConflictResolution:
    """返回保留/丢弃的下标；只有唯一多数且票数达标时才丢少数派。"""
    groups = find_claim_groups(texts, min_similarity=min_similarity)
    dropped: set[int] = set()
    for group in groups:
        if group.winner is None:
            continue
        winner = group.variants[group.winner]
        if len(winner.indices) < max(min_votes, 2):
            continue
        keep = set(winner.indices)
        dropped.update(
            {index for variant in group.variants for index in variant.indices} - keep
        )
    return ConflictResolution(
        keep=[index for index in range(len(texts)) if index not in dropped],
        dropped=sorted(dropped),
        groups=groups,
    )


__all__ = [
    "ClaimGroup",
    "ClaimVariant",
    "ConflictResolution",
    "find_claim_groups",
    "resolve_conflicts",
]
