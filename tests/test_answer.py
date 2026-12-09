from __future__ import annotations

import json

from tracerag.answer.assemble import assemble
from tracerag.answer.citations import check_citations
from tracerag.answer.gate import GatePolicy, judge_answerability
from tracerag.answer.generate import generate_answer
from tracerag.core.contracts import Citation, Evidence, GateVerdict


class FakeGenerator:
    model_id = "fake"

    def __init__(self, response: str) -> None:
        self.response = response
        self.calls: list[tuple[list[dict[str, str]], dict]] = []

    def complete(self, messages, *, json_mode=False, temperature=None, max_tokens=None) -> str:
        self.calls.append((messages, {"json_mode": json_mode}))
        return self.response


def _evidence(
    chunk_id: str,
    text: str,
    *,
    parent_id: str | None = None,
    score: float = 1.0,
) -> Evidence:
    return Evidence(
        chunk_id=chunk_id,
        doc_id="d1",
        idx=0,
        text=text,
        page_from=1,
        page_to=1,
        parent_id=parent_id,
        parent_text="父块正文" if parent_id else None,
        rerank_score=score,
    )


def test_assemble_dedupes_parent_and_numbers_citations() -> None:
    evidence = [
        _evidence("c1", "子块一", parent_id="p1", score=0.9),
        _evidence("c2", "子块二", parent_id="p1", score=0.8),
        _evidence("c3", "子块三", score=0.7),
    ]
    context = assemble(evidence, budget_tokens=1000, max_items=5)
    assert len(context.citations) == 2
    assert context.citations[0].index == 1
    assert context.citations[0].chunk_id == "c1"
    assert "父块正文" in context.text


def test_gate_parses_structured_full() -> None:
    evidence = [_evidence("c1", "储能规模约为五千万千瓦。")]
    full = FakeGenerator(
        json.dumps(
            {
                "decision": "full",
                "required": ["规模"],
                "covered": [{"fact": "规模", "evidence": [1]}],
                "missing": [],
                "conflict": {"present": False, "pairs": []},
            }
        )
    )
    decision = judge_answerability(full, "储能规模是多少？", evidence)
    assert decision.verdict is GateVerdict.FULL
    assert decision.required_facts == ["规模"]
    assert decision.covered_facts == ["规模"]
    assert not decision.degraded


def test_gate_parse_failure_is_degraded_not_none() -> None:
    evidence = [_evidence("c1", "证据")]
    decision = judge_answerability(FakeGenerator("not json"), "问题", evidence)
    assert decision.verdict is GateVerdict.PARTIAL
    assert decision.degraded


def test_strict_policy_refuses_partial() -> None:
    evidence = [_evidence("c1", "只覆盖一部分")]
    partial = FakeGenerator(
        json.dumps(
            {
                "decision": "partial",
                "required": ["甲", "乙"],
                "covered": [{"fact": "甲", "evidence": [1]}],
                "missing": ["乙"],
                "conflict": {"present": False, "pairs": []},
            }
        )
    )
    decision = judge_answerability(
        partial,
        "问题",
        evidence,
        policy=GatePolicy(response_mode="strict"),
    )
    assert decision.verdict is GateVerdict.NONE


def test_partial_min_coverage_refuses_low_coverage() -> None:
    evidence = [_evidence("c1", "只覆盖一个要素")]
    partial = FakeGenerator(
        json.dumps(
            {
                "decision": "partial",
                "required": ["甲", "乙", "丙"],
                "covered": [{"fact": "甲", "evidence": [1]}],
                "missing": ["乙", "丙"],
                "conflict": {"present": False, "pairs": []},
            }
        )
    )
    decision = judge_answerability(
        partial,
        "问题",
        evidence,
        policy=GatePolicy(partial_min_coverage=0.5),
    )
    assert decision.verdict is GateVerdict.NONE


def test_partial_with_empty_missing_keeps_partial() -> None:
    evidence = [_evidence("c1", "证据")]
    partial = FakeGenerator(
        json.dumps(
            {
                "decision": "partial",
                "required": ["甲"],
                "covered": [{"fact": "甲", "evidence": [1]}],
                "missing": [],
                "conflict": {"present": False, "pairs": []},
            }
        )
    )
    decision = judge_answerability(partial, "问题", evidence, policy=GatePolicy())
    assert decision.verdict is GateVerdict.PARTIAL
    assert decision.missing_facts == []


def test_partial_with_empty_missing_still_respects_strict_and_coverage() -> None:
    evidence = [_evidence("c1", "证据")]
    partial = FakeGenerator(
        json.dumps(
            {
                "decision": "partial",
                "required": ["甲", "乙"],
                "covered": [{"fact": "甲", "evidence": [1]}],
                "missing": [],
                "conflict": {"present": False, "pairs": []},
            }
        )
    )
    strict = judge_answerability(
        partial, "问题", evidence, policy=GatePolicy(response_mode="strict")
    )
    assert strict.verdict is GateVerdict.NONE

    coverage = judge_answerability(
        partial, "问题", evidence, policy=GatePolicy(partial_min_coverage=0.6)
    )
    assert coverage.verdict is GateVerdict.NONE


def test_conflict_policy_can_refuse() -> None:
    evidence = [_evidence("c1", "甲说是 70"), _evidence("c2", "乙说是 170")]
    conflict = FakeGenerator(
        json.dumps(
            {
                "decision": "full",
                "required": ["数值"],
                "covered": [{"fact": "数值", "evidence": [1, 2]}],
                "missing": [],
                "conflict": {"present": True, "pairs": [[1, 2]]},
            }
        )
    )
    decision = judge_answerability(
        conflict,
        "数值是多少",
        evidence,
        policy=GatePolicy(refuse_on_conflict=True),
    )
    assert decision.conflict
    assert decision.verdict is GateVerdict.NONE


def test_evidence_window_covers_all_items() -> None:
    evidence = [_evidence(f"c{i}", f"证据{i}") for i in range(1, 10)]
    generator = FakeGenerator(
        json.dumps({"decision": "none", "missing": ["没有"]})
    )
    judge_answerability(generator, "问题", evidence, max_items=8, budget_tokens=3000)
    prompt = generator.calls[0][0][1]["content"]
    assert "[8]" in prompt
    assert "[9]" not in prompt


def test_gate_none_without_evidence() -> None:
    decision = judge_answerability(FakeGenerator("{}"), "问题", [])
    assert decision.verdict is GateVerdict.NONE


def test_citation_check() -> None:
    citations = [
        Citation(index=1, chunk_id="c1", doc_id="d1", page_from=1, page_to=1),
        Citation(index=2, chunk_id="c2", doc_id="d1", page_from=2, page_to=2),
    ]
    check = check_citations("结论 [1]，另一个结论 [3]。", citations)
    assert check.used == [1, 3]
    assert check.unknown == [3]
    assert check.unused == [2]
    assert not check.ok


def test_generate_answer_uses_context() -> None:
    generator = FakeGenerator("答案 [1]")
    answer = generate_answer(generator, "问题", "[1] 证据正文", partial=False)
    assert answer == "答案 [1]"
    assert "证据正文" in generator.calls[0][0][1]["content"]
