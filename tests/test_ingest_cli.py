from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tracerag.cli import main
from tracerag.store.db import connect
from tracerag.store.documents import get_active_spec, set_active_spec

DSN = os.environ.get("TRACERAG_TEST_DSN")


def _write_corpus(root: Path) -> Path:
    docs = root / "corpus"
    docs.mkdir()
    (docs / "制度.md").write_text(
        "# 总则\n\n第一条 本制度适用于全体职工。\n\n第二条 由安全部负责解释。\n",
        encoding="utf-8",
    )
    (docs / "说明.txt").write_text("储能配置规模约为五千万千瓦。\n", encoding="utf-8")
    return docs


def test_dry_run_does_not_touch_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    docs = _write_corpus(tmp_path)
    # 故意给一个连不上的 DSN：dry-run 若碰库就会失败。
    code = main(
        [
            "ingest",
            str(docs),
            "--dry-run",
            "--dsn",
            "postgresql://nobody@127.0.0.1:1/none",
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["total"] == 2


def test_unsupported_files_are_reported_not_silent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """目录里混着不支持的格式时，必须告诉用户被跳过了多少、都是什么。"""
    docs = _write_corpus(tmp_path)
    (docs / "旧格式.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    (docs / "网页.html").write_text("<p>x</p>", encoding="utf-8")

    code = main(["ingest", str(docs), "--dry-run"])

    assert code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["skipped_unsupported"] == {".doc": 1, ".html": 1}
    assert "跳过 2 个" in captured.err
    assert ".doc" in captured.err
    assert payload["parsed"] == 2
    assert payload["failed"] == 0
    assert all(item["chunks"] >= 1 for item in payload["documents"])


def test_no_supported_files_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # .docx 已支持，这里用不支持的旧格式验证"目录里没有可入库文件"
    (tmp_path / "a.doc").write_bytes(b"\xd0\xcf\x11\xe0")

    code = main(["ingest", str(tmp_path)])

    assert code == 2
    assert "没有找到可入库的文件" in capsys.readouterr().err


def test_missing_path_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["ingest", str(tmp_path / "nope")])

    assert code == 2
    assert "路径不存在" in capsys.readouterr().err


def test_partial_failure_does_not_abort_batch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    docs = _write_corpus(tmp_path)
    (docs / "bad.txt").write_text("   ", encoding="utf-8")

    code = main(["ingest", str(docs), "--dry-run"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 1  # 有失败
    assert payload["parsed"] == 2  # 其余两个仍然解析成功
    assert payload["errors"][0]["reason"] == "empty_file"


@pytest.mark.skipif(not DSN, reason="需要 TRACERAG_TEST_DSN 指向可写测试库")
def test_ingest_writes_and_skips_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DSN
    monkeypatch.setenv("TRACERAG_MODELS__EMBEDDING__PROVIDER", "hash")
    docs = _write_corpus(tmp_path)
    # doc_id 由相对路径决定，所以两次运行必须在同一个 cwd 下
    monkeypatch.chdir(tmp_path)

    before_conn = connect(DSN)
    try:
        before_spec = get_active_spec(before_conn)
    finally:
        before_conn.close()

    doc_ids: list[str] = []
    try:
        assert main(["ingest", str(docs), "--activate", "--dsn", DSN]) == 0
        first = json.loads(capsys.readouterr().out)
        assert first["ingested"] == 2
        assert first["skipped"] == 0
        assert first["failed"] == 0
        doc_ids = [item["doc_id"] for item in first["documents"]]
        assert all(doc_id.startswith("doc_") and len(doc_id) == 20 for doc_id in doc_ids)

        conn = connect(DSN)
        try:
            rows = conn.execute(
                "SELECT doc_id, status, page_count FROM rag.documents WHERE doc_id = ANY(%s)",
                (doc_ids,),
            ).fetchall()
            assert len(rows) == 2
            assert all(row["status"] == "indexed" for row in rows)
            chunks = conn.execute(
                "SELECT count(*) AS n FROM rag.chunks WHERE doc_id = ANY(%s)", (doc_ids,)
            ).fetchone()
            assert chunks is not None and chunks["n"] > 0
        finally:
            conn.close()

        # 第二次：内容未变 → 全部跳过，不重新向量化
        assert main(["ingest", str(docs), "--dsn", DSN]) == 0
        second = json.loads(capsys.readouterr().out)
        assert second["ingested"] == 0
        assert second["skipped"] == 2

        # 改其中一份 → 只重入被改的那份
        (docs / "说明.txt").write_text("储能配置规模调整为六千万千瓦。\n", encoding="utf-8")
        assert main(["ingest", str(docs), "--dsn", DSN]) == 0
        third = json.loads(capsys.readouterr().out)
        assert third["ingested"] == 1
        assert third["skipped"] == 1
    finally:
        # 还原全局状态：retrieve() 依赖 rag.active_spec，别的测试不能被我改掉。
        cleanup = connect(DSN)
        try:
            if doc_ids:
                cleanup.execute(
                    "DELETE FROM rag.documents WHERE doc_id = ANY(%s)", (doc_ids,)
                )
            if before_spec:
                set_active_spec(cleanup, before_spec)
            else:
                cleanup.execute("DELETE FROM rag.active_spec")
            cleanup.commit()
        finally:
            cleanup.close()
