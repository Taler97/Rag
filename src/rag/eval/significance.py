"""两个比例检验：canary 的 answer_rate lift 是否显著。"""

from __future__ import annotations

import math


def two_proportion_p_value(
    treatment_success: int,
    treatment_n: int,
    control_success: int,
    control_n: int,
) -> float | None:
    if treatment_n <= 0 or control_n <= 0:
        return None
    pooled = (treatment_success + control_success) / (treatment_n + control_n)
    if pooled <= 0.0 or pooled >= 1.0:
        return 1.0
    se = math.sqrt(pooled * (1 - pooled) * (1 / treatment_n + 1 / control_n))
    if se == 0:
        return 1.0
    diff = treatment_success / treatment_n - control_success / control_n
    z = abs(diff) / se
    return round(math.erfc(z / math.sqrt(2)), 6)


__all__ = ["two_proportion_p_value"]
