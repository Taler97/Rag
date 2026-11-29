from __future__ import annotations

from uuid import uuid4

from rag.core.contracts import Citation, GateDecision, GateVerdict, TraceRecord
from rag.eval.attribution import attribute_trace


def _trace(**kwargs) -> TraceRecord:
    base = dict(
        request_id=uuid4(),
        query="问题",
        config_version="c-1",
        index_version="idx-1",
        candidates=[{"chunk_id": "c1"}],
        gate=GateDecision(verdict=GateVerdict.FULL, confidence=0.9),
        answer="答案 [1]",
        citations=[
            Citation(index=1, chunk_id="c1", doc_id="d1", page_from=1, page_to=1)
        ],
    )
    base.update(kwargs)
    return TraceRecord(**base)


def test_no_candidates_is_retrieval() -> None:
    result = attribute_trace(_trace(candidates=[]))
    assert result.stage == "retrieval"
    assert result.subtype == "no_candidates"


def test_gate_refused() -> None:
    trace = _trace(gate=GateDecision(verdict=GateVerdict.NONE, confidence=0.9))
    result = attribute_trace(trace)
    assert result.stage == "gate"
    assert result.subtype == "refused"


def test_unknown_citation() -> None:
    result = attribute_trace(_trace(answer="答案 [2]"))
    assert result.stage == "citation"
    assert result.subtype == "unknown_index"


def test_missing_citation() -> None:
    result = attribute_trace(_trace(answer="答案没有引用"))
    assert result.stage == "citation"
    assert result.subtype == "missing_citation"


def test_ok_answer() -> None:
    result = attribute_trace(_trace())
    assert result.stage == "answer"
    assert result.subtype == "ok"
