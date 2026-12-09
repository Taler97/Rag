from __future__ import annotations

import json
from pathlib import Path

from tracerag.answer.gate import GatePolicy
from tracerag.eval.l2 import auc, load_items, replay, summarize


class _CapturingPolicy:
    """记录 replay 实际交给策略的 missing，不改变判决。"""

    def __init__(self) -> None:
        self.seen: list[str] | None = None

    def apply(self, decision):
        self.seen = list(decision.missing_facts)
        return decision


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


def test_replay_applies_coverage_policy() -> None:
    records = [
        {
            "qid": "a",
            "query": "q",
            "group": "formal",
            "answerability": "partial",
            "raw_decision": "partial",
            "required": ["甲", "乙"],
            "covered": ["甲"],
            "raw_missing": ["乙"],
            "conflict": False,
            "degraded": False,
        }
    ]
    keep = replay(records, GatePolicy(partial_min_coverage=0.5))
    assert keep[0]["decision"] == "partial"
    drop = replay(records, GatePolicy(partial_min_coverage=0.6))
    assert drop[0]["decision"] == "none"


def test_replay_does_not_borrow_final_missing() -> None:
    records = [
        {
            "qid": "a",
            "query": "q",
            "group": "formal",
            "answerability": "partial",
            "raw_decision": "partial",
            "required": ["甲"],
            "covered": ["甲"],
            "raw_missing": [],
            "missing": ["final-policy-reason"],
            "conflict": False,
            "degraded": False,
        }
    ]
    policy = _CapturingPolicy()
    replay(records, policy)
    assert policy.seen == []


def test_replay_keeps_partial_with_empty_raw_missing() -> None:
    records = [
        {
            "qid": "a",
            "query": "q",
            "group": "formal",
            "answerability": "partial",
            "raw_decision": "partial",
            "required": ["甲"],
            "covered": ["甲"],
            "raw_missing": [],
            "missing": ["final-policy-reason"],
            "conflict": False,
            "degraded": False,
        }
    ]
    assert replay(records, GatePolicy(partial_min_coverage=0.0))[0]["decision"] == "partial"
