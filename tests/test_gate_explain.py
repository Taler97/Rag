from __future__ import annotations

from tracerag.core.contracts import GateDecision, GateVerdict


def test_full_says_evidence_is_enough() -> None:
    decision = GateDecision(verdict=GateVerdict.FULL, confidence=0.9)

    assert "关键事实" in decision.explain


def test_none_lists_missing_facts() -> None:
    decision = GateDecision(
        verdict=GateVerdict.NONE,
        missing_facts=["适用对象范围", "生效日期"],
    )

    assert "拒答" in decision.explain
    assert "适用对象范围" in decision.explain
    assert "生效日期" in decision.explain


def test_partial_explains_what_is_missing() -> None:
    decision = GateDecision(
        verdict=GateVerdict.PARTIAL,
        covered_facts=["处罚条款"],
        missing_facts=["适用对象范围"],
    )

    assert "一部分" in decision.explain
    assert "适用对象范围" in decision.explain


def test_degraded_is_called_out_explicitly() -> None:
    """判定器挂了要说"判定器不可用"，不能让人误以为这是一次正常判定。"""
    decision = GateDecision(
        verdict=GateVerdict.PARTIAL,
        degraded=True,
        missing_facts=["judge_unavailable"],
    )

    assert "判定器不可用" in decision.explain
    assert "可信度下降" in decision.explain


def test_explain_is_serialized_for_callers() -> None:
    payload = GateDecision(verdict=GateVerdict.FULL).model_dump()

    assert "explain" in payload
    assert isinstance(payload["explain"], str)


def test_missing_facts_are_truncated_to_three() -> None:
    decision = GateDecision(
        verdict=GateVerdict.NONE,
        missing_facts=["一", "二", "三", "四", "五"],
    )

    assert "四" not in decision.explain
    assert "一" in decision.explain
