from __future__ import annotations

from tracerag.eval.registry import validate_param_change


def test_validate_param_range_and_step() -> None:
    param = {"min_value": 30, "max_value": 150, "step": 10}
    assert validate_param_change(param, 80) is None
    assert "低于下限" in (validate_param_change(param, 20) or "")
    assert "高于上限" in (validate_param_change(param, 200) or "")
    assert "步长" in (validate_param_change(param, 85) or "")


def test_unknown_param_rejected() -> None:
    assert "未注册" in (validate_param_change(None, 1.0) or "")
