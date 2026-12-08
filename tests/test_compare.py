from __future__ import annotations

from tracerag.eval.compare import compare, flatten, sample_sizes


def _l1(hit1: float, p95: int | None = None) -> dict:
    block = {
        "n": 100,
        "hit@1": hit1,
        "hit@5": 0.9,
        "hit@10": 0.95,
        "mrr": 0.8,
        "hit@1_ci": [0.0, 1.0],
    }
    report = {
        "schema": 1,
        "level": "l1",
        "config": {"sample_sha1": "abc"},
        "groups": {"all": block},
    }
    if p95 is not None:
        report["retrieval"] = {"n": 100, "p95_ms": p95}
    return report


def test_flatten_skips_ci_lists_and_counts() -> None:
    flat = flatten(_l1(0.7))
    assert flat["all.hit@1"] == 0.7
    assert "all.n" not in flat
    assert "all.hit@1_ci" not in flat


def test_one_flip_is_not_a_regression() -> None:
    rows = compare(_l1(0.70), _l1(0.69), tolerance=0.02)
    row = next(item for item in rows if item["metric"] == "all.hit@1")
    assert row["verdict"] == "波动(≤1条)"


def test_multi_flip_is_a_regression() -> None:
    rows = compare(_l1(0.70), _l1(0.65), tolerance=0.02)
    row = next(item for item in rows if item["metric"] == "all.hit@1")
    assert row["verdict"] == "回归"


def test_lower_is_better() -> None:
    old = {"level": "l3", "config": {}, "retrieval": {"n": 100, "p95_ms": 100.0}}
    new = {"level": "l3", "config": {}, "retrieval": {"n": 100, "p95_ms": 130.0}}
    rows = compare(old, new, tolerance=0.02)
    row = next(item for item in rows if item["metric"] == "retrieval.p95_ms")
    assert row["verdict"] == "回归"


def test_sample_sizes_from_l1_and_l2() -> None:
    l2 = {"level": "l2", "all": {"n": 50, "accept_rate": 0.8, "leak_rate": 0.1}}
    assert sample_sizes(_l1(0.7))["all"] == 100
    assert sample_sizes(l2)["all"] == 50


def test_refused_is_display_only() -> None:
    old = {"level": "l3", "config": {}, "generation": {"n": 100, "refused": 1}}
    new = {"level": "l3", "config": {}, "generation": {"n": 100, "refused": 6}}
    rows = compare(old, new, tolerance=0.02)
    row = next(item for item in rows if item["metric"] == "generation.refused")
    assert row["verdict"] == "参考"
