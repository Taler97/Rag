from __future__ import annotations

from tracerag.cli import _generate_rgb_answer
from tracerag.core.config import Settings
from tracerag.core.contracts import Evidence, GateDecision, GateVerdict
from tracerag.providers.nli import NliLabel, NliResult


class _FakeGenerator:
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, messages: list[dict[str, str]], **kwargs: object) -> str:
        self.calls += 1
        return "结论是 70。[1]"


class _FakeNli:
    def classify(self, pairs: list[tuple[str, str]]) -> list[NliResult]:
        return [
            NliResult(
                label=NliLabel.ENTAILMENT,
                scores={"entailment": 0.9, "contradiction": 0.0},
            )
            for _ in pairs
        ]


def _evidence() -> Evidence:
    return Evidence(
        chunk_id="c1",
        doc_id="d1",
        idx=0,
        text="正确答案是 70。",
        page_from=1,
        page_to=1,
    )


def test_gate_none_refuses_without_calling_generator() -> None:
    generator = _FakeGenerator()
    answer, citations, check, support = _generate_rgb_answer(
        generator,
        "问题",
        [_evidence()],
        GateDecision(verdict=GateVerdict.NONE, confidence=0.95),
        Settings(),
        None,
    )
    assert answer == "根据当前资料无法回答这个问题。"
    assert citations == []
    assert check.used == []
    assert support is None
    assert generator.calls == 0


def test_gate_partial_generates_and_checks_citations() -> None:
    generator = _FakeGenerator()
    answer, citations, check, support = _generate_rgb_answer(
        generator,
        "问题",
        [_evidence()],
        GateDecision(verdict=GateVerdict.PARTIAL, confidence=0.7),
        Settings(),
        None,
    )
    assert answer == "结论是 70。[1]"
    assert len(citations) == 1
    assert check.used == [1]
    assert support is None
    assert generator.calls == 1


def test_gate_partial_with_nli_returns_support() -> None:
    generator = _FakeGenerator()
    _, _, _, support = _generate_rgb_answer(
        generator,
        "问题",
        [_evidence()],
        GateDecision(verdict=GateVerdict.PARTIAL, confidence=0.7),
        Settings(),
        _FakeNli(),
    )
    assert support is not None
    assert support.claims[0].citation_indices == [1]
    assert support.claims[0].supported is True
