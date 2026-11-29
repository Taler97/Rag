"""证据一致性：近重复文本差异检测。

RGB 的 positive_wrong 通常是 positive 的逐字改写，只替换一个数字或实体。
先用序列对齐找差异片段，再按数字/否定/实体分类冲突。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum
from itertools import combinations

_NUMBER = re.compile(r"\d+(?:\.\d+)?%?")
_NEGATIONS = ("不是", "没有", "未", "并非", "不能", "无", "错误", "否认")
_PUNCT = re.compile(r"[\s\u3000，。；：、！？（）()《》“”\"'·,.!?;:\[\]【】—-]+")


class Relation(StrEnum):
    SAME = "same"
    COMPATIBLE = "compatible"
    UNRELATED = "unrelated"
    NUMERIC_CONFLICT = "numeric_conflict"
    NEGATION_CONFLICT = "negation_conflict"
    ENTITY_CONFLICT = "entity_conflict"


@dataclass(frozen=True)
class PairResult:
    relation: Relation
    similarity: float
    differences: list[tuple[str, str]] = field(default_factory=list)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return _PUNCT.sub("", text).lower()


def numbers(text: str) -> set[str]:
    return set(_NUMBER.findall(unicodedata.normalize("NFKC", text)))


def _has_negation(text: str) -> bool:
    return any(word in text for word in _NEGATIONS)


def _meaningful(segment: str) -> bool:
    return bool(_PUNCT.sub("", segment))


def pair_relation(a: str, b: str, *, threshold: float = 0.8) -> PairResult:
    from difflib import SequenceMatcher

    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return PairResult(Relation.UNRELATED, 0.0)
    matcher = SequenceMatcher(None, na, nb, autojunk=False)
    similarity = matcher.ratio()
    if similarity < 0.55:
        return PairResult(Relation.UNRELATED, similarity)

    differences: list[tuple[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        left = na[i1:i2]
        right = nb[j1:j2]
        if _meaningful(left) or _meaningful(right):
            differences.append((left, right))

    if not differences:
        return PairResult(Relation.SAME, similarity)

    numeric_left = numbers(a)
    numeric_right = numbers(b)
    if numeric_left != numeric_right:
        return PairResult(Relation.NUMERIC_CONFLICT, similarity, differences)

    if _has_negation(a) != _has_negation(b):
        return PairResult(Relation.NEGATION_CONFLICT, similarity, differences)

    if similarity >= threshold and any(
        _meaningful(left) or _meaningful(right) for left, right in differences
    ):
        return PairResult(Relation.ENTITY_CONFLICT, similarity, differences)

    return PairResult(Relation.COMPATIBLE, similarity, differences)


def is_conflict(result: PairResult) -> bool:
    return result.relation in {
        Relation.NUMERIC_CONFLICT,
        Relation.NEGATION_CONFLICT,
        Relation.ENTITY_CONFLICT,
    }


def find_conflicts(passages: list[str]) -> list[tuple[int, int, PairResult]]:
    conflicts: list[tuple[int, int, PairResult]] = []
    for i, j in combinations(range(len(passages)), 2):
        result = pair_relation(passages[i], passages[j])
        if is_conflict(result):
            conflicts.append((i, j, result))
    return conflicts


__all__ = [
    "PairResult",
    "Relation",
    "find_conflicts",
    "is_conflict",
    "normalize",
    "numbers",
    "pair_relation",
]
