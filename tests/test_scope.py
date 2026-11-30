from __future__ import annotations

from rag.analysis.scope import (
    ScopeRelation,
    classify_pair,
    extract_scope,
)
from rag.providers.nli import NliLabel, NliResult


class _FakeNli:
    def __init__(self, label: NliLabel, scores: dict[str, float]) -> None:
        self.label = label
        self.scores = scores

    def classify(self, pairs):
        return [NliResult(label=self.label, scores=self.scores) for _ in pairs]


def test_extract_scope_splits_qualifier_and_head() -> None:
    frame = extract_scope("正极材料的能量密度由什么决定？")
    assert frame.qualifier == "正极材料"
    assert frame.head == "能量密度"
    assert frame.predicate == "determine"


def test_query_narrower_and_broader() -> None:
    q = "正极材料的能量密度由什么决定？"
    doc = "电池的能量密度由正极材料、负极和电解液共同决定。"
    assert classify_pair(q, doc).relation is ScopeRelation.QUERY_NARROWER
    assert classify_pair(doc, q).relation is ScopeRelation.QUERY_BROADER


def test_sibling_and_unrelated() -> None:
    assert (
        classify_pair(
            "正极材料的能量密度由什么决定？",
            "负极材料的能量密度由什么决定？",
        ).relation
        is ScopeRelation.SIBLING
    )
    assert (
        classify_pair(
            "光伏组件的转换效率由什么决定？",
            "正极材料的能量密度由什么决定？",
        ).relation
        is ScopeRelation.UNRELATED
    )


def test_contradiction_by_polarity_and_number() -> None:
    assert (
        classify_pair(
            "正极材料能量密度由压实密度决定。",
            "正极材料能量密度不由压实密度决定。",
        ).relation
        is ScopeRelation.CONTRADICTION
    )
    assert (
        classify_pair(
            "第六届立法会有70个议席。",
            "第六届立法会有170个议席。",
        ).relation
        is ScopeRelation.CONTRADICTION
    )


def test_nli_only_runs_on_same_scope() -> None:
    nli = _FakeNli(NliLabel.CONTRADICTION, {"contradiction": 0.9, "entailment": 0.05})
    decision = classify_pair(
        "正极材料能量密度由压实密度决定。",
        "正极材料能量密度由压实密度决定。",
        nli=nli,
    )
    assert decision.relation is ScopeRelation.CONTRADICTION
    assert decision.reason == "syntax+nli"


def test_nli_is_skipped_for_scope_mismatch() -> None:
    nli = _FakeNli(NliLabel.CONTRADICTION, {"contradiction": 0.9})
    decision = classify_pair(
        "正极材料的能量密度由什么决定？",
        "电池的能量密度由正极材料决定。",
        nli=nli,
    )
    assert decision.relation is ScopeRelation.QUERY_NARROWER
    assert decision.nli_label is None
