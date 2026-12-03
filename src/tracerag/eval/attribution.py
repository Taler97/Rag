"""失败归因：从 trace 信号定位阶段，再用反事实结果收敛子类。

设计约束（development-guide §10.3）：

- 单看 trace 只能定位“可能阶段”；要区分召回 / 排序 / 闸门 / 生成，必须做反事实；
- 反事实分两层：确定性信号（gold 是否在候选、是否在上下文、是否被引用）和
  可选 LLM 复测（金标证据能否答对、关闭 rerank 能否答对）；
- LLM 只负责“答对/答错”，阶段定位仍由消融结果决定，不让 LLM 直接猜阶段。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tracerag.answer.citations import check_citations
from tracerag.core.contracts import GateVerdict, TraceRecord


@dataclass(frozen=True)
class Attribution:
    stage: str
    subtype: str
    confidence: float
    suggested_action: str
    evidence: dict[str, object]


_ACTIONS: dict[str, str] = {
    "retrieval": "检查语料覆盖、召回深度与过滤条件；先确认 gold 是否进入候选集",
    "ranking": "检查 rerank / top_k / 去重；用关闭 rerank 的反事实对照",
    "gate": "复核闸门判定；检查证据覆盖率、阈值与 gold 证据下的判定",
    "generation": "检查 prompt / 生成模型；用金标证据复测是否仍答错",
    "citation": "检查引用编号与 claim 支持关系，不只校验编号是否存在",
    "answer": "无需处理",
}


def _action(stage: str, subtype: str) -> str:
    detail = {
        "gold_not_recalled": "扩大 recall_k、检查过滤条件或补语料",
        "gold_not_selected": "检查 rerank 与 top_k；确认 gold 是否被错误降权",
        "rerank_dropped_gold": "关闭 rerank 做对照；检查 rerank 模型与候选截断",
        "rerank_hurts": "关闭 rerank 做对照；当前排序反而伤害了正确证据",
        "false_reject": "闸门在已有 gold 证据时仍拒答，优先检查闸门阈值/prompt",
        "gold_context_failed": "金标证据也答错，问题在生成/prompt，不在检索",
        "context_contamination": "金标证据可答对、混入上下文后答错，检查去重/冲突/预算",
        "gold_not_cited": "答案没有引用 gold，检查生成是否忽略证据或引用分配",
        "unknown_index": "生成引用了不存在的编号，检查编号分配与 prompt",
        "missing_citation": "答案没有任何引用，检查生成约束",
    }.get(subtype)
    base = _ACTIONS.get(stage, "检查对应阶段")
    return f"{detail}；{base}" if detail else base


def _ids(items: list[dict[str, Any]], key: str = "chunk_id") -> list[str]:
    out: list[str] = []
    for item in items:
        value = item.get(key)
        if value is not None:
            out.append(str(value))
    return out


def _best_candidate_rank(candidates: list[dict[str, Any]], gold: set[str]) -> int | None:
    """候选集内按最终可用分数排序，返回 gold 的最好名次。"""
    if not candidates or not gold:
        return None
    def score(item: dict[str, Any]) -> float:
        value = item.get("rerank_score")
        if value is None:
            value = item.get("vec_score")
        return float(value or 0.0)

    ordered = sorted(candidates, key=score, reverse=True)
    for index, item in enumerate(ordered, start=1):
        if item.get("chunk_id") in gold:
            return index
    return None


def _normalise_gate(value: GateVerdict | str | None) -> str | None:
    if value is None:
        return None
    return value.value if isinstance(value, GateVerdict) else str(value)


def attribute_trace(
    trace: TraceRecord,
    *,
    gold_chunk_ids: list[str] | None = None,
    answer_correct: bool | None = None,
    oracle_answer_correct: bool | None = None,
    rerank_off_answer_correct: bool | None = None,
    gate_with_gold: GateVerdict | str | None = None,
) -> Attribution:
    """归因主入口。

    ``gold_chunk_ids`` 为空时退化为 v0 的 trace 信号归因；提供 gold 后，优先用
    “gold 是否在候选 / 上下文 / 引用”做确定性定位。``*_answer_correct`` 和
    ``gate_with_gold`` 是可选反事实结果，由调用方（`attribution_deep`）提供。
    """
    candidates = [item for item in trace.candidates if isinstance(item, dict)]
    candidate_ids = _ids(candidates)
    context_ids = _ids([item for item in trace.context if isinstance(item, dict)])
    gold = {str(item) for item in (gold_chunk_ids or []) if item}
    check = check_citations(trace.answer or "", trace.citations)
    cited = {citation.chunk_id for citation in trace.citations if citation.index in check.used}

    evidence: dict[str, object] = {
        "candidates": len(candidates),
        "context_items": len(context_ids),
        "gold_chunk_ids": sorted(gold),
        "gold_in_candidates": sorted(gold & set(candidate_ids)),
        "gold_in_context": sorted(gold & set(context_ids)),
        "gold_cited": sorted(gold & cited),
        "gold_candidate_rank": _best_candidate_rank(candidates, gold),
        "gold_context_rank": next(
            (index for index, chunk_id in enumerate(context_ids, start=1) if chunk_id in gold),
            None,
        ),
        "gate": trace.gate.verdict.value if trace.gate else None,
        "gate_confidence": trace.gate.confidence if trace.gate else None,
        "gate_with_gold": _normalise_gate(gate_with_gold),
        "answer_present": bool(trace.answer),
        "answer_correct": answer_correct,
        "oracle_answer_correct": oracle_answer_correct,
        "rerank_off_answer_correct": rerank_off_answer_correct,
        "citation_used": check.used,
        "citation_unknown": check.unknown,
        "citation_unused": check.unused,
    }

    def make(stage: str, subtype: str, confidence: float) -> Attribution:
        return Attribution(
            stage=stage,
            subtype=subtype,
            confidence=confidence,
            suggested_action=_action(stage, subtype),
            evidence=evidence,
        )

    if not candidates:
        subtype = "gold_not_recalled" if gold else "no_candidates"
        return make("retrieval", subtype, 0.9)

    if gold:
        if not (gold & set(candidate_ids)):
            return make("retrieval", "gold_not_recalled", 0.9)
        if not (gold & set(context_ids)):
            if rerank_off_answer_correct is True and answer_correct is False:
                return make("ranking", "rerank_dropped_gold", 0.85)
            return make("ranking", "gold_not_selected", 0.8)

        if trace.gate is None:
            return make("gate", "missing_decision", 0.7)
        if trace.gate is not None and trace.gate.verdict is GateVerdict.NONE:
            if _normalise_gate(gate_with_gold) in {"full", "partial"}:
                return make("gate", "false_reject", 0.8)
            return make("gate", "gold_evidence_rejected", 0.6)

        if not trace.answer:
            return make("generation", "empty_answer", 0.8)
        if check.unknown:
            return make("citation", "unknown_index", 0.85)
        if not check.used:
            return make("citation", "missing_citation", 0.8)

        if answer_correct is True:
            return make("answer", "ok", 0.7)
        if answer_correct is False:
            if oracle_answer_correct is False:
                return make("generation", "gold_context_failed", 0.8)
            if rerank_off_answer_correct is True:
                return make("ranking", "rerank_hurts", 0.7)
            if oracle_answer_correct is True:
                return make("generation", "context_contamination", 0.7)
            return make("generation", "answer_wrong", 0.6)

        if not (gold & cited):
            return make("generation", "gold_not_cited", 0.55)
        if trace.gate is not None and trace.gate.verdict is GateVerdict.PARTIAL:
            return make("gate", "partial_answer", 0.5)
        return make("answer", "unverified", 0.4)

    # 没有 gold 时只能做 trace 层归因；这是 v0 行为，但保留完整证据字段。
    if trace.gate is None:
        return make("gate", "missing_decision", 0.7)
    if trace.gate.verdict is GateVerdict.NONE:
        return make("gate", "refused", 0.65)
    if not trace.answer:
        return make("generation", "empty_answer", 0.8)
    if check.unknown:
        return make("citation", "unknown_index", 0.85)
    if not check.used:
        return make("citation", "missing_citation", 0.8)
    if answer_correct is False:
        if oracle_answer_correct is False:
            return make("generation", "gold_context_failed", 0.7)
        return make("generation", "answer_wrong", 0.55)
    if trace.gate.verdict is GateVerdict.PARTIAL:
        return make("gate", "partial_answer", 0.5)
    return make("answer", "ok" if answer_correct is True else "unverified", 0.5)


__all__ = ["Attribution", "attribute_trace"]
