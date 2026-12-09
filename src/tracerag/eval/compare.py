"""两份评测报告的比较：Δ、单条翻转容差、回归判定。

原则：
- 只比较两份报告都有的指标，不跨层拼接；
- 速率指标用 ``1/n`` 作为“单条翻转”容差，避免 n=30 时把 1 条当退化；
- 越小越好的指标单独列，不能统一按“上升=变好”处理。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LOWER_IS_BETTER = frozenset(
    {
        "leak_rate",
        "p50_ms",
        "p95_ms",
        "unknown_citations",
        "errors",
        "error_rate",
        "followed_fake_rate",
    }
)
#: 只展示、不参与回归判定：拒答数本身没有方向，拒对了是好事，拒错了才是坏事。
DISPLAY_ONLY = frozenset({"refused"})
RATE_METRICS = frozenset(
    {
        "hit@1",
        "hit@5",
        "hit@10",
        "mrr",
        "accept_rate",
        "leak_rate",
        "answer_accuracy",
        "followed_fake_rate",
        "kept_gold_rate",
        "mean_support_rate",
        "supported_rate",
    }
)
_SKIP_KEYS = frozenset({"n", "positives", "negatives", "scored", "unresolved", "accepted_n"})


def _scalar(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def flatten(report: dict[str, Any]) -> dict[str, float]:
    """把 L1/L2/L3 报告拍平成 ``scope.metric -> value``。只取标量。"""
    out: dict[str, float] = {}
    groups = report.get("groups")
    if isinstance(groups, dict):
        for group, block in groups.items():
            if not isinstance(block, dict):
                continue
            for key, value in block.items():
                if key in _SKIP_KEYS or key.endswith("_ci"):
                    continue
                if _scalar(value):
                    out[f"{group}.{key}"] = float(value)

    for scope, block in report.items():
        if scope in {"config", "groups", "records", "unresolved"}:
            continue
        if not isinstance(block, dict):
            continue
        if "leak_rate" in block and "accept_rate" in block:
            for key, value in block.items():
                if key in _SKIP_KEYS or key.endswith("_ci"):
                    continue
                if _scalar(value):
                    out[f"{scope}.{key}"] = float(value)
            continue
        if scope in {"retrieval", "generation", "counterfactual", "support"}:
            for key, value in block.items():
                if key in _SKIP_KEYS or key.endswith("_ci"):
                    continue
                if _scalar(value):
                    out[f"{scope}.{key}"] = float(value)
    return out


def sample_sizes(report: dict[str, Any]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    groups = report.get("groups")
    if isinstance(groups, dict):
        for group, block in groups.items():
            if isinstance(block, dict) and isinstance(block.get("n"), int):
                sizes[group] = int(block["n"])
    for scope in ("retrieval", "generation", "counterfactual", "support"):
        block = report.get(scope)
        if isinstance(block, dict) and isinstance(block.get("n"), int):
            sizes[scope] = int(block["n"])
    for scope, block in report.items():
        if isinstance(block, dict) and "leak_rate" in block and isinstance(block.get("n"), int):
            sizes[scope] = int(block["n"])
    return sizes


def compare(
    old: dict[str, Any],
    new: dict[str, Any],
    *,
    tolerance: float = 0.02,
) -> list[dict[str, Any]]:
    old_flat = flatten(old)
    new_flat = flatten(new)
    old_sizes = sample_sizes(old)
    new_sizes = sample_sizes(new)
    rows: list[dict[str, Any]] = []
    for key in sorted(old_flat.keys() & new_flat.keys()):
        before, after = old_flat[key], new_flat[key]
        delta = after - before
        metric = key.rsplit(".", 1)[-1]
        scope = key.rsplit(".", 1)[0] if "." in key else ""
        worse = delta > 0 if metric in LOWER_IS_BETTER else delta < 0
        size = new_sizes.get(scope, old_sizes.get(scope))
        one_flip = (1.0 / size) if size and metric in RATE_METRICS else None
        if metric in DISPLAY_ONLY:
            verdict = "参考"
        elif not worse:
            verdict = "ok"
        elif one_flip is not None and abs(delta) <= one_flip + 1e-9:
            verdict = "波动(≤1条)"
        elif abs(delta) <= tolerance:
            verdict = "波动"
        else:
            verdict = "回归"
        rows.append(
            {
                "metric": key,
                "old": round(before, 4),
                "new": round(after, 4),
                "delta": round(delta, 4),
                "verdict": verdict,
            }
        )
    return rows


def render(rows: list[dict[str, Any]], *, tolerance: float) -> tuple[str, int]:
    if not rows:
        return "两份报告没有可比较的共同指标", 2
    width = max(len(row["metric"]) for row in rows)
    lines = [f"{'指标'.ljust(width)}  {'旧':>10}  {'新':>10}  {'Δ':>10}  判定"]
    regressions = 0
    for row in rows:
        if row["verdict"] == "回归":
            regressions += 1
        lines.append(
            f"{row['metric'].ljust(width)}  {row['old']:10.4f}  {row['new']:10.4f}  "
            f"{row['delta']:+10.4f}  {row['verdict']}"
        )
    lines.append("")
    result = "通过" if regressions == 0 else "未通过"
    lines.append(f"回归 {regressions} 项（容差 {tolerance}）→ {result}")
    return "\n".join(lines), (0 if regressions == 0 else 1)


def run(old_path: Path, new_path: Path, *, tolerance: float = 0.02) -> int:
    old = json.loads(old_path.read_text(encoding="utf-8"))
    new = json.loads(new_path.read_text(encoding="utf-8"))
    old_cfg = old.get("config") or {}
    new_cfg = new.get("config") or {}
    old_sample = old_cfg.get("sample_sha1") or "-"
    new_sample = new_cfg.get("sample_sha1") or "-"
    old_embed = old_cfg.get("embedding") or "-"
    new_embed = new_cfg.get("embedding") or "-"
    print(f"旧  {old_path.name:32s} {old.get('level', '?'):3s} spec={old_embed}")
    print(f"新  {new_path.name:32s} {new.get('level', '?'):3s} spec={new_embed}")
    if old_embed != new_embed and old_embed != "-" and new_embed != "-":
        print("警告：两份报告的向量空间不同，Δ 不代表单一变量变化")
    if old_sample != new_sample and old_sample != "-" and new_sample != "-":
        print(f"警告：两份报告的样本不同（{old_sample} vs {new_sample}），Δ 不代表改动效果")
    print()
    text, code = render(compare(old, new, tolerance=tolerance), tolerance=tolerance)
    print(text)
    return code


__all__ = [
    "DISPLAY_ONLY",
    "LOWER_IS_BETTER",
    "RATE_METRICS",
    "compare",
    "flatten",
    "render",
    "run",
    "sample_sizes",
]
