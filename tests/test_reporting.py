from __future__ import annotations

from tracerag.eval.reporting import (
    all_requested_metrics,
    bootstrap_ci,
    metrics_with_ci,
    sample_fingerprint,
)


def test_sample_fingerprint_is_order_independent_and_sensitive() -> None:
    assert sample_fingerprint(["b", "a"]) == sample_fingerprint(["a", "b"])
    assert sample_fingerprint(["a", "b"]) != sample_fingerprint(["a", "c"])
    assert len(sample_fingerprint(["a"])) == 12


def test_bootstrap_ci_is_deterministic_and_empty_safe() -> None:
    values = [1.0, 0.0, 1.0, 1.0]
    assert bootstrap_ci(values) == bootstrap_ci(values)
    assert bootstrap_ci([]) == [0.0, 0.0]
    low, high = bootstrap_ci(values)
    assert 0.0 <= low <= high <= 1.0


def test_metrics_with_ci_includes_rates_and_bounds() -> None:
    block = metrics_with_ci(
        {
            "hit@1": [1.0, 0.0, 1.0],
            "hit@5": [1.0, 1.0, 1.0],
            "hit@10": [1.0, 1.0, 1.0],
            "mrr": [1.0, 0.0, 1.0],
        }
    )
    assert block["n"] == 3
    assert block["hit@1"] == 0.6667
    assert block["hit@5"] == 1.0
    assert block["hit@1_ci"][0] <= block["hit@1"] <= block["hit@1_ci"][1]


def test_all_requested_metrics_counts_unresolved_as_miss() -> None:
    groups = {
        "all": {"hit@1": [1.0, 1.0], "hit@5": [1.0, 1.0], "hit@10": [1.0, 1.0], "mrr": [1.0, 1.0]},
        "qtype=direct": {
            "hit@1": [1.0],
            "hit@5": [1.0],
            "hit@10": [1.0],
            "mrr": [1.0],
        },
    }
    out = all_requested_metrics(groups, {"all": 2, "qtype=direct": 1})
    assert out["all"]["n"] == 4
    assert out["all"]["scored"] == 2
    assert out["all"]["unresolved"] == 2
    assert out["all"]["hit@1"] == 0.5
    assert out["all"]["mrr"] == 0.5
    assert out["qtype=direct"]["hit@1"] == 0.5
