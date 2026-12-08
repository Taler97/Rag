"""L2 可答性评测：指标与汇总。

只做纯计算；检索与 judge 由 CLI 注入，方便单测和离线重放。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tracerag.answer.gate import GatePolicy
from tracerag.core.contracts import GateDecision, GateVerdict
from tracerag.eval.reporting import bootstrap_ci

POSITIVE = frozenset({"answerable", "partial"})
NEGATIVE = frozenset({"unanswerable"})
DECISION_SCORE = {"full": 1.0, "partial": 0.5, "none": 0.0}


def load_items(path: str | Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        raw = json.loads(line)
        qid = str(raw.get("qid") or raw.get("id") or "")
        query = str(raw.get("query") or "")
        label = str(raw.get("answerability") or "")
        if not qid or not query or label not in POSITIVE | NEGATIVE:
            raise ValueError(f"L2 记录缺少 qid/query/answerability: {raw}")
        if qid in seen:
            continue
        seen.add(qid)
        items.append(
            {
                "qid": qid,
                "query": query,
                "group": str(raw.get("group") or "unknown"),
                "answerability": label,
                "source": str(raw.get("source") or "unknown"),
            }
        )
    return items


def auc(pos: list[float], neg: list[float]) -> float | None:
    if not pos or not neg:
        return None
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return round(wins / (len(pos) * len(neg)), 4)


def summarize_block(records: list[dict[str, Any]]) -> dict[str, Any]:
    pos = [r for r in records if r["answerability"] in POSITIVE]
    neg = [r for r in records if r["answerability"] in NEGATIVE]
    pos_scores = [DECISION_SCORE.get(str(r["decision"]), 0.0) for r in pos]
    neg_scores = [DECISION_SCORE.get(str(r["decision"]), 0.0) for r in neg]
    # 判定失败（error）不是“回答”，不能算 accepted；但仍保留在分母里。
    accept_values = [1.0 if r["decision"] in {"full", "partial"} else 0.0 for r in pos]
    leak_values = [1.0 if r["decision"] in {"full", "partial"} else 0.0 for r in neg]
    decisions: dict[str, int] = {}
    for record in records:
        key = str(record["decision"])
        decisions[key] = decisions.get(key, 0) + 1
    return {
        "n": len(records),
        "positives": len(pos),
        "negatives": len(neg),
        "auc": auc(pos_scores, neg_scores),
        "accept_rate": round(sum(accept_values) / len(pos), 4) if pos else 0.0,
        "accept_rate_ci": bootstrap_ci(accept_values) if pos else [0.0, 0.0],
        "leak_rate": round(sum(leak_values) / len(neg), 4) if neg else 0.0,
        "leak_rate_ci": bootstrap_ci(leak_values) if neg else [0.0, 0.0],
        "errors": sum(1 for r in records if r.get("error")),
        "degraded": sum(1 for r in records if r.get("degraded")),
        "conflict": sum(1 for r in records if r.get("conflict")),
        "decisions": decisions,
    }


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    groups = sorted({str(r["group"]) for r in records})
    return {
        "all": summarize_block(records),
        **{group: summarize_block([r for r in records if r["group"] == group]) for group in groups},
    }


def replay(records: list[dict[str, Any]], policy: GatePolicy) -> list[dict[str, Any]]:
    """用已有 raw decision 重放策略，不重跑 LLM。

    旧报告没有 ``raw_decision`` 时退回 ``decision``，只能做“近似重放”，
    不能恢复已被策略降级的 partial。
    """
    replayed: list[dict[str, Any]] = []
    for record in records:
        raw = str(record.get("raw_decision") or record["decision"])
        if "raw_missing" in record:
            missing = list(record.get("raw_missing") or [])
        else:
            missing = list(record.get("missing") or [])
        decision = GateDecision(
            verdict=GateVerdict(raw),
            required_facts=list(record.get("required") or []),
            covered_facts=list(record.get("covered") or []),
            missing_facts=missing,
            conflict=bool(record.get("conflict", False)),
            degraded=bool(record.get("degraded", False)),
        )
        final = policy.apply(decision)
        replayed.append({**record, "decision": final.verdict.value})
    return replayed


__all__ = [
    "DECISION_SCORE",
    "NEGATIVE",
    "POSITIVE",
    "auc",
    "load_items",
    "replay",
    "summarize",
    "summarize_block",
]
