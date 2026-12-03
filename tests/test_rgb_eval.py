from __future__ import annotations

from tracerag.eval.rgb import answer_matches


def test_numeric_answer_boundary() -> None:
    assert answer_matches("70", "共有70个议席")
    assert not answer_matches("70", "共有170个议席")
    assert answer_matches("70", "70")


def test_text_answer_containment() -> None:
    assert answer_matches("香港特别行政区", "答案：香港特别行政区。")
    assert not answer_matches("北京", "上海")
