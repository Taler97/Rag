"""NLI 冲突检测与规则+NLI 混合。"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations

from tracerag.analysis.consistency import PairResult, Relation, is_conflict, pair_relation
from tracerag.providers.nli import NliClient, NliLabel, NliResult


@dataclass(frozen=True)
class NliConflict:
    left: int
    right: int
    result: NliResult


def _pairs(passages: list[str]) -> list[tuple[int, int, str, str]]:
    return [
        (i, j, passages[i], passages[j])
        for i, j in combinations(range(len(passages)), 2)
    ]


def classify_pairs(client: NliClient, passages: list[str]) -> list[tuple[int, int, NliResult]]:
    pairs = _pairs(passages)
    results = client.classify([(left, right) for _, _, left, right in pairs])
    return [
        (i, j, result)
        for (i, j, _, _), result in zip(pairs, results, strict=True)
    ]


def find_nli_conflicts(
    client: NliClient,
    passages: list[str],
    *,
    threshold: float = 0.5,
) -> list[NliConflict]:
    conflicts: list[NliConflict] = []
    for i, j, result in classify_pairs(client, passages):
        if result.label is NliLabel.CONTRADICTION and result.contradiction_score >= threshold:
            conflicts.append(NliConflict(i, j, result))
    return conflicts


def hybrid_pair(
    rule: PairResult,
    nli: NliResult,
    *,
    nli_threshold: float = 0.5,
    overlap_threshold: float = 0.5,
) -> bool:
    if is_conflict(rule):
        return True
    return (
        nli.label is NliLabel.CONTRADICTION
        and nli.contradiction_score >= nli_threshold
        and rule.similarity >= overlap_threshold
    )


def find_hybrid_conflicts(
    client: NliClient,
    passages: list[str],
    *,
    nli_threshold: float = 0.5,
    overlap_threshold: float = 0.5,
) -> list[NliConflict]:
    conflicts: list[NliConflict] = []
    for i, j, result in classify_pairs(client, passages):
        rule = pair_relation(passages[i], passages[j])
        if hybrid_pair(
            rule, result, nli_threshold=nli_threshold, overlap_threshold=overlap_threshold
        ):
            conflicts.append(NliConflict(i, j, result))
    return conflicts


__all__ = [
    "NliConflict",
    "classify_pairs",
    "find_hybrid_conflicts",
    "find_nli_conflicts",
    "hybrid_pair",
    "Relation",
]
