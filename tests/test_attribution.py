from __future__ import annotations

from uuid import uuid4

from tracerag.core.contracts import Citation, Evidence, GateDecision, GateVerdict, TraceRecord
from tracerag.eval.attribution import attribute_trace
from tracerag.eval.attribution_deep import attribute_trace_deep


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
    assert result.subtype == "unverified"


def test_ok_answer_with_judge() -> None:
    result = attribute_trace(_trace(), answer_correct=True)
    assert result.stage == "answer"
    assert result.subtype == "ok"


def test_gold_not_recalled_is_retrieval() -> None:
    result = attribute_trace(_trace(), gold_chunk_ids=["c2"])
    assert result.stage == "retrieval"
    assert result.subtype == "gold_not_recalled"
    assert result.evidence["gold_in_candidates"] == []


def test_gold_in_candidates_not_context_is_ranking() -> None:
    trace = _trace(
        candidates=[{"chunk_id": "c1", "vec_score": 0.9}, {"chunk_id": "c2", "vec_score": 0.8}],
        context=[{"chunk_id": "c1", "rank": 1}],
    )
    result = attribute_trace(trace, gold_chunk_ids=["c2"])
    assert result.stage == "ranking"
    assert result.subtype == "gold_not_selected"


def test_rerank_dropped_gold() -> None:
    trace = _trace(
        candidates=[{"chunk_id": "c1", "vec_score": 0.9}, {"chunk_id": "c2", "vec_score": 0.8}],
        context=[{"chunk_id": "c1", "rank": 1}],
    )
    result = attribute_trace(
        trace,
        gold_chunk_ids=["c2"],
        answer_correct=False,
        rerank_off_answer_correct=True,
    )
    assert result.stage == "ranking"
    assert result.subtype == "rerank_dropped_gold"


def test_gold_in_context_gate_none_is_false_reject() -> None:
    trace = _trace(
        candidates=[{"chunk_id": "c1"}],
        context=[{"chunk_id": "c1", "rank": 1}],
        gate=GateDecision(verdict=GateVerdict.NONE, confidence=0.9),
    )
    result = attribute_trace(trace, gold_chunk_ids=["c1"], gate_with_gold="full")
    assert result.stage == "gate"
    assert result.subtype == "false_reject"


def test_gold_context_failed_is_generation() -> None:
    trace = _trace(
        candidates=[{"chunk_id": "c1"}],
        context=[{"chunk_id": "c1", "rank": 1}],
    )
    result = attribute_trace(
        trace,
        gold_chunk_ids=["c1"],
        answer_correct=False,
        oracle_answer_correct=False,
    )
    assert result.stage == "generation"
    assert result.subtype == "gold_context_failed"


def test_context_contamination() -> None:
    trace = _trace(
        candidates=[{"chunk_id": "c1"}],
        context=[{"chunk_id": "c1", "rank": 1}],
    )
    result = attribute_trace(
        trace,
        gold_chunk_ids=["c1"],
        answer_correct=False,
        oracle_answer_correct=True,
    )
    assert result.stage == "generation"
    assert result.subtype == "context_contamination"


def test_gold_in_context_not_cited() -> None:
    trace = _trace(
        candidates=[{"chunk_id": "c1"}],
        context=[{"chunk_id": "c1", "rank": 1}],
        citations=[Citation(index=1, chunk_id="c2", doc_id="d1", page_from=1, page_to=1)],
    )
    result = attribute_trace(trace, gold_chunk_ids=["c1"])
    assert result.stage == "generation"
    assert result.subtype == "gold_not_cited"


class _FakeGenerator:
    model_id = "fake"

    def complete(self, messages, *, json_mode=False, temperature=None, max_tokens=None) -> str:
        system = messages[0]["content"]
        if "答案判分器" in system:
            return '{"correct": true, "confidence": 0.9, "reason": "一致"}'
        if "可答性判定器" in system:
            return '{"verdict": "full", "confidence": 0.9}'
        return "答案 [1]"


def test_deep_attribution_runs_counterfactuals(monkeypatch) -> None:
    evidence = Evidence(
        chunk_id="c1",
        doc_id="d1",
        idx=0,
        text="证据正文",
        page_from=1,
        page_to=1,
        vec_score=0.9,
    )
    trace = _trace(
        candidates=[{"chunk_id": "c1", "vec_score": 0.9}],
        context=[{"chunk_id": "c1", "rank": 1}],
    )
    monkeypatch.setattr(
        "tracerag.eval.attribution_deep.fetch_chunks", lambda _conn, _ids: {"c1": evidence}
    )
    result = attribute_trace_deep(
        object(),  # type: ignore[arg-type]
        trace,
        generator=_FakeGenerator(),  # type: ignore[arg-type]
        gold_chunk_ids=["c1"],
        gold_answer="标准答案",
    )
    assert result.stage == "answer"
    assert result.subtype == "ok"
    counterfactual = result.evidence["counterfactual"]
    assert isinstance(counterfactual, dict)
    assert counterfactual["oracle_answer"] == "答案 [1]"
