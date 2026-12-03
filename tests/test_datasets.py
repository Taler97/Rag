from __future__ import annotations

from pathlib import Path

from tracerag.eval.datasets import group_qrels, load_qrels, load_queries


def test_load_jsonl_queries(tmp_path: Path) -> None:
    path = tmp_path / "queries.jsonl"
    path.write_text(
        '{"id":"q1","query":"你好","language":"zh"}\n'
        '{"id":"q2","query":"hello","language":"en"}\n',
        encoding="utf-8",
    )
    queries = load_queries(path)
    assert [q.id for q in queries] == ["q1", "q2"]
    assert queries[0].level == "l1"


def test_group_qrels(tmp_path: Path) -> None:
    path = tmp_path / "qrels.json"
    path.write_text(
        '[{"query_id":"q1","doc_content_hash":"d1","grade":1},'
        '{"query_id":"q1","doc_content_hash":"d2","grade":0}]',
        encoding="utf-8",
    )
    grouped = group_qrels(load_qrels(path))
    assert grouped == {"q1": {"d1"}}
