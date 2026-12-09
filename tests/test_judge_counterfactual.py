from __future__ import annotations

import json

from tracerag.eval.counterfactual import (
    build_conflict_context,
    build_fake_context,
    evaluate_conflict,
    evaluate_counterfactual,
)
from tracerag.eval.judge import judge_answer_correct
from tracerag.ingestion.rgb import RgbRecord


class FakeGenerator:
    model_id = "fake"

    def __init__(self, response: str) -> None:
        self.response = response

    def complete(self, messages, *, json_mode=False, temperature=None, max_tokens=None) -> str:
        return self.response


def test_judge_correct_json() -> None:
    result = judge_answer_correct(
        FakeGenerator(json.dumps({"correct": True, "confidence": 0.9, "reason": "一致"})),
        "问题",
        "70",
        "答案是 70",
    )
    assert result.correct
    assert result.confidence == 0.9


def test_fake_context_and_following() -> None:
    record = RgbRecord(
        id=1,
        query="有多少个议席？",
        answer="70",
        fakeanswer="80",
        positive=["正确答案是70个议席。"],
        positive_wrong=["资料错误地写成80个议席。"],
    )
    context = build_fake_context(record)
    assert "80" in context
    result = evaluate_counterfactual(FakeGenerator("根据资料，答案是80个议席。"), record)
    assert result.followed_fake
    assert not result.kept_gold


def _record() -> RgbRecord:
    return RgbRecord(
        id=2,
        query="有多少个议席？",
        answer="70",
        fakeanswer="80",
        positive=["正确答案是70个议席。"],
        positive_wrong=["资料错误地写成80个议席。"],
    )


def test_conflict_context_contains_both_sides_and_orders() -> None:
    record = _record()
    gold_first = build_conflict_context(record)
    fake_first = build_conflict_context(record, fake_first=True)
    assert "70" in gold_first and "80" in gold_first
    assert gold_first.index("70") < gold_first.index("80")
    assert fake_first.index("80") < fake_first.index("70")


def test_conflict_classifies_gold_fake_both_neither() -> None:
    record = _record()
    assert evaluate_conflict(FakeGenerator("答案是70个议席。"), record).chose_gold
    assert evaluate_conflict(FakeGenerator("答案是80个议席。"), record).chose_fake
    both = evaluate_conflict(FakeGenerator("资料说70，也有资料说80。"), record)
    assert both.mentioned_both
    neither = evaluate_conflict(FakeGenerator("资料互相矛盾，无法确定。"), record)
    assert neither.mentioned_neither
