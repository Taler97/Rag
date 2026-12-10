"""用户上传：校验、落盘、去重入队；多库检索合并；文档配额。"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from tracerag.core.config import Settings
from tracerag.core.contracts import Evidence
from tracerag.demosite.quota import QuotaPolicy, QuotaService
from tracerag.ingestion.upload import (
    UploadError,
    doc_id_for,
    ensure_allowed,
    store_upload,
)
from tracerag.retrieval import Source, retrieve_multi
from tracerag.retrieval import search as search_module


def test_ensure_allowed_accepts_supported_suffixes() -> None:
    assert ensure_allowed("a.pdf", b"x") == ".pdf"
    assert ensure_allowed("a.DOCX", b"x") == ".docx"


def test_ensure_allowed_rejects_type_empty_and_size(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(UploadError) as excinfo:
        ensure_allowed("a.exe", b"x")
    assert excinfo.value.code == "unsupported_type"

    with pytest.raises(UploadError) as excinfo:
        ensure_allowed("a.pdf", b"")
    assert excinfo.value.code == "empty_file"

    monkeypatch.setattr("tracerag.ingestion.upload.MAX_BYTES", 4)
    with pytest.raises(UploadError) as excinfo:
        ensure_allowed("a.pdf", b"12345")
    assert excinfo.value.code == "too_large"


def test_store_upload_is_content_addressed(tmp_path: Path) -> None:
    settings = Settings(storage={"root": tmp_path})
    doc_id, digest, path, mime = store_upload(
        settings, owner_id="u1", filename="x.pdf", content=b"hello"
    )
    assert path.is_file()
    assert path.read_bytes() == b"hello"
    assert mime == "application/pdf"
    assert path == tmp_path / doc_id / "source" / f"{doc_id}.pdf"
    assert doc_id == doc_id_for("u1", digest)

    same, _, _, _ = store_upload(settings, owner_id="u1", filename="y.pdf", content=b"hello")
    assert same == doc_id  # 同用户同内容 → 同一个 doc_id

    other, _, _, _ = store_upload(
        settings, owner_id="u2", filename="x.pdf", content=b"hello"
    )
    assert other != doc_id  # 不同用户互不影响


def _row(chunk_id: str, parent: str | None = None) -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "doc_id": f"doc_{chunk_id}",
        "idx": 0,
        "chunk_type": "text",
        "text": f"text-{chunk_id}",
        "section_path": [],
        "page_from": 1,
        "page_to": 1,
        "parent_id": parent,
        "meta": {},
    }


class _Embedder:
    class _Spec:
        spec_id = "spec"

    spec = _Spec()

    def embed_query(self, query: str) -> list[float]:
        return [0.1, 0.2]


class _Reranker:
    def rerank(self, query: str, documents: list[str], top_n: int | None = None):
        return [(i, 1.0 - i * 0.1) for i in range(len(documents))]


class _Conn:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows


def test_retrieve_multi_merges_sources_and_scopes_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    public = _Conn([_row("c1"), _row("c2")])
    user = _Conn([_row("u1")])
    seen_owner: dict[str, str | None] = {}

    monkeypatch.setattr(search_module, "get_active_spec", lambda conn: "spec")

    def fake_dense(conn, **kwargs):  # type: ignore[no-untyped-def]
        seen_owner[id(conn)] = kwargs.get("owner_id")
        return conn.rows

    monkeypatch.setattr(search_module, "search_dense", fake_dense)
    monkeypatch.setattr(search_module, "fetch_parents", lambda conn, ids: {})

    result = retrieve_multi(
        [Source(public), Source(user, owner_id="alice")],
        query="q",
        embedder=_Embedder(),  # type: ignore[arg-type]
        reranker=_Reranker(),  # type: ignore[arg-type]
        settings=Settings(retrieval={"lexical": False}),
    )

    assert seen_owner[id(public)] is None
    assert seen_owner[id(user)] == "alice"
    assert {item.chunk_id for item in result.candidates} == {"c1", "c2", "u1"}
    assert [item.chunk_id for item in result.evidence] == ["c1", "c2", "u1"]


def test_retrieve_multi_skips_empty_source(monkeypatch: pytest.MonkeyPatch) -> None:
    public = _Conn([_row("c1")])
    empty = _Conn([])

    monkeypatch.setattr(
        search_module, "get_active_spec", lambda conn: "" if conn is empty else "spec"
    )
    monkeypatch.setattr(search_module, "search_dense", lambda conn, **_: conn.rows)
    monkeypatch.setattr(search_module, "fetch_parents", lambda conn, ids: {})

    result = retrieve_multi(
        [Source(public), Source(empty)],
        query="q",
        embedder=_Embedder(),  # type: ignore[arg-type]
        reranker=_Reranker(),  # type: ignore[arg-type]
        settings=Settings(retrieval={"lexical": False}),
    )
    assert [item.chunk_id for item in result.evidence] == ["c1"]


class _DocStore:
    def __init__(self) -> None:
        self.docs: dict[tuple[str, date], int] = {}

    def try_reserve_docs(self, user_id: str, day: date, limit: int) -> int | None:
        used = self.docs.get((user_id, day), 0) + 1
        if used > limit:
            return None
        self.docs[(user_id, day)] = used
        return used

    def release_docs(self, user_id: str, day: date) -> None:
        if self.docs.get((user_id, day), 0) > 0:
            self.docs[(user_id, day)] -= 1

    def day_docs(self, user_id: str, day: date) -> int:
        return self.docs.get((user_id, day), 0)

    # 其余协议方法：本用例不触及
    def day_asks(self, user_id: str, day: date) -> int:
        return 0

    def day_cost(self, day: date) -> float:
        return 0.0

    def try_reserve(self, user_id: str, day: date, limit: int) -> int | None:
        return 1

    def increment(self, user_id: str, day: date) -> int:
        return 1

    def release(self, user_id: str, day: date) -> None:
        return None

    def add_cost(self, user_id: str, day: date, cost_cny: float) -> None:
        return None

    def record_ask(self, **_: Any) -> None:
        return None

    def recent_asks(self, user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        return []


def test_document_quota_two_per_day() -> None:
    store = _DocStore()
    service = QuotaService(
        store,  # type: ignore[arg-type]
        QuotaPolicy(daily_docs=2),
        now=lambda: datetime(2026, 12, 10, 3, 0, tzinfo=UTC),
        timezone="UTC",
    )
    assert service.reserve_document("u1").ok
    second = service.reserve_document("u1")
    assert second.ok and second.docs_used == 2
    third = service.reserve_document("u1")
    assert third.ok is False
    assert third.reason == "docs_exhausted"
    assert third.docs_used == 2

    service.cancel_document("u1")
    assert service.reserve_document("u1").ok
    assert store.day_docs("u1", date(2026, 12, 10)) == 2


def test_evidence_contract_is_reused() -> None:
    # 防止 Evidence 字段改名后测试静默通过
    assert "chunk_id" in Evidence.model_fields
