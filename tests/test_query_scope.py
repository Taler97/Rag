from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tracerag.api import app as api_module
from tracerag.core.config import Settings
from tracerag.core.contracts import Evidence, GateDecision, GateVerdict
from tracerag.retrieval import RetrievalResult


class _FakeConn:
    def __init__(self, known: int) -> None:
        self._known = known

    def execute(self, *_args, **_kwargs):
        return self

    def fetchone(self):
        return {"n": self._known}

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


class _FakeGenerator:
    last_usage = {"prompt_tokens": 10, "completion_tokens": 5}


def _evidence() -> Evidence:
    return Evidence(chunk_id="c1", doc_id="doc_a", idx=0, text="证据", page_from=1, page_to=1)


def _setup(monkeypatch, known: int, captured: dict[str, object]) -> None:
    settings = Settings()
    monkeypatch.setattr(api_module, "get_settings", lambda: settings)
    monkeypatch.setattr(api_module, "build_embedder", lambda _: object())
    monkeypatch.setattr(api_module, "build_reranker", lambda _: object())
    monkeypatch.setattr(api_module, "build_generator", lambda _: _FakeGenerator())
    monkeypatch.setattr(api_module, "connect", lambda _: _FakeConn(known))
    monkeypatch.setattr(api_module, "get_active_spec", lambda _: "spec-test")
    monkeypatch.setattr(api_module, "get_active_index_version", lambda *_: "idx-test")

    def fake_retrieve(*_args, **kwargs) -> RetrievalResult:
        captured.update(kwargs)
        return RetrievalResult(
            evidence=[_evidence()],
            candidates=[_evidence()],
            latency_ms={"total_ms": 1.0},
        )

    monkeypatch.setattr(api_module, "retrieve_multi", fake_retrieve)
    monkeypatch.setattr(
        api_module,
        "judge_answerability",
        lambda *_, **__: GateDecision(verdict=GateVerdict.PARTIAL, confidence=0.6),
    )
    monkeypatch.setattr(api_module, "generate_answer", lambda *_, **__: "答案 [1]")
    monkeypatch.setattr(api_module, "write_trace", lambda *_, **__: None)


def test_doc_ids_are_passed_to_retrieval(monkeypatch) -> None:
    captured: dict[str, object] = {}
    _setup(monkeypatch, known=2, captured=captured)
    with TestClient(api_module.app) as client:
        response = client.post(
            "/v1/query",
            json={"query": "只看这两份", "doc_ids": ["doc_a", "doc_b", "doc_a"]},
        )
    assert response.status_code == 200
    assert captured["doc_ids"] == ["doc_a", "doc_b"]


def test_unknown_doc_id_is_rejected(monkeypatch) -> None:
    captured: dict[str, object] = {}
    _setup(monkeypatch, known=1, captured=captured)
    with TestClient(api_module.app) as client:
        response = client.post(
            "/v1/query",
            json={"query": "范围里有不存在的文档", "doc_ids": ["doc_a", "doc_missing"]},
        )
    assert response.status_code == 422
    assert captured == {}


def test_empty_doc_ids_means_whole_corpus(monkeypatch) -> None:
    captured: dict[str, object] = {}
    _setup(monkeypatch, known=0, captured=captured)
    with TestClient(api_module.app) as client:
        response = client.post("/v1/query", json={"query": "全库", "doc_ids": []})
    assert response.status_code == 200
    assert captured["doc_ids"] is None


def test_download_name_uses_title_and_suffix(tmp_path: Path) -> None:
    path = tmp_path / "doc_abcdef.pdf"
    path.write_bytes(b"x")
    name = api_module._download_name("储能/方案:2025", path, "application/pdf")
    assert name == "储能 方案 2025.pdf"


def test_safe_source_rejects_path_traversal(tmp_path: Path) -> None:
    (tmp_path / "doc_abcdef.pdf").write_bytes(b"x")
    assert api_module._safe_source(tmp_path, "doc_abcdef") is not None
    assert api_module._safe_source(tmp_path, "../../etc/passwd") is None
    assert api_module._safe_source(tmp_path, "doc_missing") is None
