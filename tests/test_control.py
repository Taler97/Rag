from __future__ import annotations

import pytest

from tracerag.core.control import assign_arm, bucket, is_control_holdout


def test_bucket_is_stable_and_bounded() -> None:
    rid = "8f3c1f7e-0000-4000-8000-000000000001"
    assert bucket(rid) == bucket(rid)
    assert 0 <= bucket(rid) < 100
    assert bucket(rid, "a") != bucket(rid, "b")


def test_control_ratio_is_approximately_ten_percent() -> None:
    ids = [f"request-{i}" for i in range(5000)]
    control = sum(is_control_holdout(rid, 0.10) for rid in ids)
    ratio = control / len(ids)
    assert 0.08 <= ratio <= 0.12


def test_assign_arm_is_deterministic() -> None:
    rid = "abc"
    assert assign_arm(rid, "exp-1", 0.5) == assign_arm(rid, "exp-1", 0.5)
    assert assign_arm(rid, "exp-1", 0.0) == "control"
    assert assign_arm(rid, "exp-1", 1.0) == "treatment"


def test_invalid_ratio() -> None:
    with pytest.raises(ValueError):
        is_control_holdout("x", 1.1)
