from __future__ import annotations

from uuid import uuid4

from tracerag.core.config import Settings
from tracerag.core.contracts import GateDecision, GateVerdict, TraceRecord
from tracerag.eval.controllers import propose_controllers


def _trace(latency: float) -> TraceRecord:
    return TraceRecord(
        request_id=uuid4(),
        query="q",
        config_version="c1",
        index_version="i1",
        latency_ms={"total_ms": latency},
    )


def test_latency_proposes_rerank_reduction() -> None:
    settings = Settings(retrieval={"rerank_top_n": 30})
    proposals = propose_controllers([_trace(5000.0)], [], settings)
    assert proposals and proposals[0].param == "retrieval.rerank_top_n"


def test_retrieval_failures_propose_recall_and_ef() -> None:
    settings = Settings()
    failures = [{"stage": "retrieval", "subtype": "gold_not_recalled"}]
    proposals = propose_controllers([_trace(100.0)], failures, settings)
    assert {proposal.param for proposal in proposals} == {
        "retrieval.recall_k",
        "retrieval.ef_search",
    }


def test_gate_none_proposes_threshold() -> None:
    trace = _trace(100.0).model_copy(
        update={"gate": GateDecision(verdict=GateVerdict.NONE)}
    )
    proposals = propose_controllers([trace], [], Settings())
    assert any(proposal.param == "gate.threshold" for proposal in proposals)


def test_high_cost_proposes_context_budget() -> None:
    trace = _trace(100.0).model_copy(update={"cost_cny": 0.1})
    proposals = propose_controllers([trace], [], Settings())
    assert any(proposal.param == "retrieval.context_budget" for proposal in proposals)
