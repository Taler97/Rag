"""对照流量与 canary 分桶。

规则：同一 request_id + salt 永远得到同一个桶；用 sha256，不依赖 Python hash 的随机种子。
"""

from __future__ import annotations

import hashlib
from typing import Literal

Arm = Literal["control", "treatment"]


def bucket(request_id: str, salt: str = "") -> int:
    """返回 0-99 的稳定桶号。"""
    digest = hashlib.sha256(f"{salt}:{request_id}".encode()).hexdigest()
    return int(digest[:8], 16) % 100


def _threshold(ratio: float) -> int:
    if not 0.0 <= ratio <= 1.0:
        raise ValueError(f"ratio 必须在 [0, 1] 内: {ratio}")
    if ratio <= 0.0:
        return 0
    return max(1, min(100, round(ratio * 100)))


def is_control_holdout(request_id: str, ratio: float = 0.10, salt: str = "holdout") -> bool:
    """永久对照流量：固定比例走冻结配置，不参与自动调参。"""
    return bucket(request_id, salt) < _threshold(ratio)


def assign_arm(request_id: str, experiment_id: str, ratio: float = 0.05) -> Arm:
    """Canary 分流：ratio 比例进入 treatment，其余留在 control。"""
    key = f"{experiment_id}:{request_id}"
    return "treatment" if bucket(key, "canary") < _threshold(ratio) else "control"


__all__ = ["Arm", "assign_arm", "bucket", "is_control_holdout"]
