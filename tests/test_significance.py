from __future__ import annotations

from tracerag.eval.significance import two_proportion_p_value


def test_significant_lift() -> None:
    p = two_proportion_p_value(90, 100, 70, 100)
    assert p is not None and p < 0.05


def test_equal_rates_not_significant() -> None:
    assert two_proportion_p_value(70, 100, 70, 100) == 1.0


def test_empty_sample() -> None:
    assert two_proportion_p_value(0, 0, 0, 0) is None
