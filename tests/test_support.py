from __future__ import annotations

from rag.answer.support import check_answer_support, split_claims
from rag.core.contracts import Citation, Evidence
from rag.providers.nli import NliLabel, NliResult


class _FakeNli:
    def __init__(self, results: list[NliResult]) -> None:
        self.results = results
        self.pairs: list[tuple[str, str]] = []

    def classify(self, pairs: list[tuple[str, str]]) -> list[NliResult]:
        self.pairs = pairs
        return self.results


def _evidence(chunk_id: str, text: str) -> Evidence:
    return Evidence(
        chunk_id=chunk_id,
        doc_id="d1",
        idx=0,
        text=text,
        page_from=1,
        page_to=1,
    )


def _citation(index: int, chunk_id: str) -> Citation:
    return Citation(index=index, chunk_id=chunk_id, doc_id="d1", page_from=1, page_to=1)


def test_split_claims_removes_citations_and_short_fragments() -> None:
    claims = split_claims("结论是70。[1]\n\n[2] 另一个说法是170。")
    assert claims == ["结论是70。[1]", "[2] 另一个说法是170。"]


def test_support_marks_entailment_and_contradiction() -> None:
    nli = _FakeNli(
        [
            NliResult(label=NliLabel.ENTAILMENT, scores={"entailment": 0.9, "contradiction": 0.05}),
            NliResult(
                label=NliLabel.CONTRADICTION,
                scores={"entailment": 0.1, "contradiction": 0.8},
            ),
        ]
    )
    result = check_answer_support(
        nli,
        "结论是70。[1] 另一个说法是170。[2]",
        [_citation(1, "c1"), _citation(2, "c2")],
        [_evidence("c1", "正确答案是70。"), _evidence("c2", "错误答案是80。")],
        threshold=0.5,
    )
    assert result.support_rate == 0.5
    assert result.contradicted_claims == 1
    assert result.claims[0].supported
    assert not result.claims[1].supported
    assert len(nli.pairs) == 2


def test_claim_without_citation_is_unattributed() -> None:
    nli = _FakeNli([])
    result = check_answer_support(
        nli,
        "这是一句没有引用的结论。",
        [_citation(1, "c1")],
        [_evidence("c1", "证据")],
    )
    assert result.claims[0].label == "unattributed"
    assert result.coverage == 0.0
    assert result.supported is False


def test_scope_mismatch_skips_nli() -> None:
    nli = _FakeNli([])
    result = check_answer_support(
        nli,
        "电池能量密度由正极材料决定。[1]",
        [_citation(1, "c1")],
        [_evidence("c1", "正极材料能量密度由比容量决定。")],
    )
    assert result.claims[0].label == "scope_mismatch"
    assert nli.pairs == []
    assert result.supported is False
