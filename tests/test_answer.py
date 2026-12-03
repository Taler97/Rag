from __future__ import annotations

import json

from tracerag.answer.assemble import assemble
from tracerag.answer.citations import check_citations
from tracerag.answer.gate import judge_answerability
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


def test_gate_full_and_low_confidence_downgrade() -> None:
    evidence = [_evidence("c1", "储能规模约为五千万千瓦。")]
    full = FakeGenerator(
        json.dumps(
            {"verdict": "full", "confidence": 0.9, "covered_facts": ["规模"], "missing_facts": []}
        )
    )
    decision = judge_answerability(full, "储能规模是多少？", evidence, threshold=0.55)
    assert decision.verdict is GateVerdict.FULL

    low = FakeGenerator(json.dumps({"verdict": "full", "confidence": 0.3}))
    decision = judge_answerability(low, "储能规模是多少？", evidence, threshold=0.55)
    assert decision.verdict is GateVerdict.PARTIAL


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
