from __future__ import annotations

from uuid import uuid4

import pytest
from pydantic import ValidationError

from tracerag.core.contracts import (
    Citation,
    EmbeddingSpec,
    Evidence,
    GateDecision,
    GateVerdict,
    TraceRecord,
)


def test_embedding_spec_id_and_fingerprint() -> None:
    spec = EmbeddingSpec(model_id="qwen3-embedding-0.6b", dim=1024)
    assert spec.spec_id == "qwen3-embedding-0.6b@1024@v1"
    assert spec.fingerprint() == spec.fingerprint()

    prefixed = spec.model_copy(update={"query_prefix": "query: "})
    assert prefixed.spec_id == spec.spec_id
    assert prefixed.fingerprint() != spec.fingerprint()


def test_gate_decision_rejects_unknown_verdict() -> None:
    with pytest.raises(ValidationError):
        GateDecision(verdict="maybe")  # type: ignore[arg-type]


def test_trace_roundtrip_json() -> None:
    trace = TraceRecord(
        request_id=uuid4(),
        query="测试问题",
        config_version="c-1",
        index_version="idx-1",
        gate=GateDecision(verdict=GateVerdict.PARTIAL, confidence=0.7),
        citations=[
            Citation(index=1, chunk_id="c1", doc_id="d1", page_from=1, page_to=2)
        ],
        latency_ms={"embed": 12.0},
    )
    data = trace.model_dump_json()
    assert "测试问题" in data
    assert "partial" in data


def test_evidence_defaults() -> None:
    ev = Evidence(chunk_id="c1", doc_id="d1", idx=0, text="x", page_from=1, page_to=1)
    assert ev.section_path == []
    assert ev.parent_text is None
