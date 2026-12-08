from __future__ import annotations

import json
from pathlib import Path

from tracerag.eval.l2 import auc, load_items, summarize


def _record(qid: str, group: str, label: str, decision: str, error: str | None = None) -> dict:
    return {
        "qid": qid,
        "query": qid,
        "group": group,
        "answerability": label,
        "decision": decision,
        "error": error,
    }


def test_summary_keeps_errors_in_denominator() -> None:
    records = [
        _record("p1", "formal", "answerable", "full"),
        _record("p2", "formal", "partial", "none"),
        _record("n1", "formal", "unanswerable", "none"),
        _record("n2", "formal", "unanswerable", "error", error="boom"),
    ]
    report = summarize(records)
    assert report["formal"]["n"] == 4
    assert report["formal"]["positives"] == 2
    assert report["formal"]["negatives"] == 2
    assert report["formal"]["accept_rate"] == 0.5
    assert report["formal"]["leak_rate"] == 0.0
    assert report["formal"]["errors"] == 1


def test_auc_undefined_without_both_classes() -> None:
    assert auc([], []) is None
    assert auc([1.0], []) is None
    assert auc([1.0], [0.0]) == 1.0


def test_load_items_deduplicates_and_validates(tmp_path: Path) -> None:
    path = tmp_path / "l2.jsonl"
    rows = [
        {"qid": "a", "query": "q", "group": "formal", "answerability": "answerable"},
        {"qid": "a", "query": "q", "group": "formal", "answerability": "answerable"},
        {"qid": "b", "query": "q2", "group": "domain_out", "answerability": "unanswerable"},
    ]
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows),
        encoding="utf-8",
    )
    items = load_items(path)
    assert [item["qid"] for item in items] == ["a", "b"]
