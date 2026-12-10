from __future__ import annotations

from fastapi.testclient import TestClient

from tracerag.api import app as api_module
from tracerag.core.config import Settings
from tracerag.core.contracts import AnswerSupport, Evidence, GateDecision, GateVerdict
from tracerag.retrieval import RetrievalResult


class _FakeConn:
    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeGenerator:
    last_usage = {"prompt_tokens": 100, "completion_tokens": 50}


def _evidence() -> Evidence:
    return Evidence(
        chunk_id="c1",
        doc_id="d1",
        idx=0,
        text="证据",
        page_from=1,
        page_to=1,
        vec_score=0.8,
        rerank_score=0.9,
    )


def test_query_trace_uses_effective_config_and_full_candidates(monkeypatch) -> None:
    settings = Settings(
        models={
            "llm": {
                "input_price_per_1k": 0.002,
                "output_price_per_1k": 0.008,
            }
        }
    )
    captured: dict[str, object] = {}

    monkeypatch.setattr(api_module, "get_settings", lambda: settings)
    monkeypatch.setattr(api_module, "build_embedder", lambda _: object())
    monkeypatch.setattr(api_module, "build_reranker", lambda _: object())
    monkeypatch.setattr(api_module, "build_generator", lambda _: _FakeGenerator())
    monkeypatch.setattr(api_module, "connect", lambda _: _FakeConn())
    monkeypatch.setattr(api_module, "get_active_spec", lambda _: "spec-test")
    monkeypatch.setattr(api_module, "get_active_index_version", lambda *_: "idx-test")
    monkeypatch.setattr(
        api_module,
        "retrieve_multi",
        lambda *_, **__: RetrievalResult(
            evidence=[_evidence()],
            candidates=[_evidence()],
            latency_ms={"total_ms": 1.0},
        ),
    )
    monkeypatch.setattr(
        api_module,
        "judge_answerability",
        lambda *_, **__: GateDecision(verdict=GateVerdict.PARTIAL, confidence=0.6),
    )
    monkeypatch.setattr(api_module, "generate_answer", lambda *_, **__: "答案 [1]")
    monkeypatch.setattr(
        api_module, "write_trace", lambda _conn, trace: captured.update(trace=trace)
    )

    with TestClient(api_module.app) as client:
        response = client.post("/v1/query", json={"query": "测试问题"})

    assert response.status_code == 200
    trace = captured["trace"]
    assert trace.config_version == settings.config_version
    assert trace.index_version == "idx-test"
    assert trace.candidates[0]["chunk_id"] == "c1"
    # gate + generate 各一次，fake generator 两次返回同一 usage，所以成本相加。
    assert trace.cost_cny == 0.0012
    payload = response.json()
    assert payload["candidates"][0]["chunk_id"] == "c1"
    assert payload["candidates"][0]["rerank_score"] == 0.9


def test_query_adds_nli_support_when_enabled(monkeypatch) -> None:
    settings = Settings(nli={"online": True})
    captured: dict[str, object] = {}
    support = AnswerSupport(supported=True, support_rate=1.0, coverage=1.0, claims=[])

    monkeypatch.setattr(api_module, "get_settings", lambda: settings)
    monkeypatch.setattr(api_module, "build_embedder", lambda _: object())
    monkeypatch.setattr(api_module, "build_reranker", lambda _: object())
    monkeypatch.setattr(api_module, "build_generator", lambda _: _FakeGenerator())
    monkeypatch.setattr(api_module, "build_nli", lambda _: object())
    monkeypatch.setattr(api_module, "check_answer_support", lambda *_, **__: support)
    monkeypatch.setattr(api_module, "connect", lambda _: _FakeConn())
    monkeypatch.setattr(api_module, "get_active_spec", lambda _: "spec-test")
    monkeypatch.setattr(api_module, "get_active_index_version", lambda *_: "idx-test")
    monkeypatch.setattr(
        api_module,
        "retrieve_multi",
        lambda *_, **__: RetrievalResult(
            evidence=[_evidence()],
            candidates=[_evidence()],
            latency_ms={"total_ms": 1.0},
        ),
    )
    monkeypatch.setattr(
        api_module,
        "judge_answerability",
        lambda *_, **__: GateDecision(verdict=GateVerdict.PARTIAL, confidence=0.6),
    )
    monkeypatch.setattr(api_module, "generate_answer", lambda *_, **__: "答案 [1]")
    monkeypatch.setattr(
        api_module, "write_trace", lambda _conn, trace: captured.update(trace=trace)
    )

    with TestClient(api_module.app) as client:
        response = client.post("/v1/query", json={"query": "测试问题"})

    assert response.status_code == 200
    assert response.json()["support"]["supported"] is True
    assert captured["trace"].support is not None
