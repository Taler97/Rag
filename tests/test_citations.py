from __future__ import annotations

from tracerag.answer.citations import (
    check_citations,
    extract_citation_indices,
    strip_citations,
)
from tracerag.answer.support import check_answer_support
from tracerag.core.contracts import Citation, Evidence
from tracerag.providers.nli import NliLabel, NliResult


def _citation(index: int, chunk_id: str = "c1") -> Citation:
    return Citation(index=index, chunk_id=chunk_id, doc_id="d1", page_from=1, page_to=1)


def _evidence(chunk_id: str, text: str) -> Evidence:
    return Evidence(chunk_id=chunk_id, doc_id="d1", idx=0, text=text, page_from=1, page_to=1)


def test_extracts_single_and_ordered_unique() -> None:
    assert extract_citation_indices("结论[1]，补充[1]。") == [1]
    assert extract_citation_indices("两个来源[2][1]。") == [2, 1]


def test_expands_lists_and_ranges() -> None:
    assert extract_citation_indices("结论[1,2]。") == [1, 2]
    assert extract_citation_indices("结论[3-5]。") == [3, 4, 5]
    assert extract_citation_indices("结论[1, 3–5，7]。") == [1, 3, 4, 5, 7]


def test_full_width_comma_is_supported() -> None:
    assert extract_citation_indices("结论[1，2]。") == [1, 2]


def test_range_cap_only_keeps_ends() -> None:
    # 区间过大时不展开，只保留两端；999999 不在 citations 里，应报未知。
    check = check_citations("结论[1-999999]。", [_citation(1)])
    assert check.used == [1, 999999]
    assert check.unknown == [999999]


def test_unknown_and_unused_are_reported() -> None:
    check = check_citations("结论[1,2]。", [_citation(1), _citation(3)])
    assert check.used == [1, 2]
    assert check.unknown == [2]
    assert check.unused == [3]
    assert check.ok is False


def test_strip_citations_removes_lists_and_ranges() -> None:
    assert strip_citations("结论[1,2] 与补充[3-5]。") == "结论 与补充。"


class _FakeNli:
    def __init__(self) -> None:
        self.pairs: list[tuple[str, str]] = []

    def classify(self, pairs: list[tuple[str, str]]) -> list[NliResult]:
        self.pairs = pairs
        return [
            NliResult(
                label=NliLabel.ENTAILMENT,
                scores={"entailment": 0.9, "contradiction": 0.0},
            )
            for _ in pairs
        ]


def test_support_uses_expanded_citations_for_claims() -> None:
    nli = _FakeNli()
    result = check_answer_support(
        nli,
        "结论是 70。[1,2]",
        [_citation(1, "c1"), _citation(2, "c2")],
        [_evidence("c1", "正确答案是 70。"), _evidence("c2", "另一个来源也说是 70。")],
    )
    assert len(nli.pairs) == 1
    assert result.claims[0].citation_indices == [1, 2]
    assert result.coverage == 1.0
    assert result.claims[0].label == "entailment"
