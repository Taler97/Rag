"""评测报告的可对账字段：样本指纹、bootstrap 置信区间、未解析分母。

这些字段不改变指标定义，只回答两个问题：

1. 两份报告是不是同一批题？（``sample_fingerprint``）
2. 一个差值是不是超过抽样噪声？（``bootstrap_ci``）

刻意保持“无依赖、纯函数”，避免报告逻辑和数据库/模型耦合。
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

SCHEMA = 1
#: 报告里参与 bootstrap 的速率指标；键名与 groups 里的指标名一致。
RATE_METRICS = ("hit@1", "hit@5", "hit@10", "mrr")


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sample_fingerprint(qids: Iterable[str]) -> str:
    """排序后 qid 集合的 sha1 前 12 位。

    合成集/人工集会重新生成；同一份报告文件名下可能不是同一批题。
    没有指纹时，两个数字看起来能比，实际是两份不同的考卷。
    """
    joined = "\n".join(sorted(str(qid) for qid in qids))
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:12]


def bootstrap_ci(
    values: Sequence[float],
    *,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 7,
) -> list[float]:
    """百分位 bootstrap 均值置信区间。

    对逐条贡献值重采样，而不是对聚合值重采样；n 很小时 CI 会自然变宽，
    这正是需要被看见的东西。返回 ``[low, high]``，保留 4 位小数。
    """
    samples = [float(value) for value in values]
    if not samples:
        return [0.0, 0.0]
    rng = random.Random(seed)
    size = len(samples)
    means: list[float] = []
    for _ in range(n_boot):
        total = 0.0
        for _ in range(size):
            total += samples[rng.randrange(size)]
        means.append(total / size)
    means.sort()
    low = means[int(n_boot * alpha / 2)]
    high = means[min(n_boot - 1, int(n_boot * (1 - alpha / 2)) - 1)]
    return [round(low, 4), round(high, 4)]


def metrics_with_ci(bucket: dict[str, list[float]]) -> dict[str, Any]:
    """给一个 group 的逐条指标加均值与 95% CI。"""
    n = len(bucket.get("mrr", []))
    out: dict[str, Any] = {"n": n}
    for name in RATE_METRICS:
        values = bucket.get(name, [])
        out[name] = round(sum(values) / n, 4) if n else 0.0
        out[f"{name}_ci"] = bootstrap_ci(values)
    return out


def all_requested_metrics(
    groups: dict[str, dict[str, list[float]]],
    unresolved_counts: dict[str, int],
) -> dict[str, dict[str, Any]]:
    """把未解析 query 按 miss=0 计入分母，输出 ``all_requested`` 口径。

    ``groups`` 里只含解析成功的 query；未解析的 query 不是“没发生”，
    它们只是 locator 没对上。把两者一起报，避免难样本被移出分母后指标虚高。
    """
    out: dict[str, dict[str, Any]] = {}
    for key in sorted(set(groups) | set(unresolved_counts)):
        bucket = groups.get(key, {})
        scored = len(bucket.get("mrr", []))
        unresolved = int(unresolved_counts.get(key, 0))
        total = scored + unresolved
        block: dict[str, Any] = {
            "n": total,
            "scored": scored,
            "unresolved": unresolved,
        }
        for name in RATE_METRICS:
            values = bucket.get(name, [])
            block[name] = round(sum(values) / total, 4) if total else 0.0
        out[key] = block
    return out


__all__ = [
    "RATE_METRICS",
    "SCHEMA",
    "all_requested_metrics",
    "bootstrap_ci",
    "metrics_with_ci",
    "now_iso",
    "sample_fingerprint",
]
