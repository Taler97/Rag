"""失败归因 v0：先用 trace 信号做阶段定位，后续再反事实重跑。"""

from __future__ import annotations

from dataclasses import dataclass

from rag.answer.citations import check_citations
from rag.core.contracts import GateVerdict, TraceRecord


@dataclass(frozen=True)
class Attribution:
    stage: str
    subtype: str
    confidence: float
    suggested_action: str
    evidence: dict[str, object]


def attribute_trace(trace: TraceRecord) -> Attribution:
    candidate_count = len(trace.candidates)
    if candidate_count == 0:
        return Attribution(
            stage="retrieval",
            subtype="no_candidates",
            confidence=0.9,
            suggested_action="检查语料覆盖、过滤条件与召回深度",
            evidence={"candidates": 0},
        )

    if trace.gate is None:
        return Attribution(
            stage="gate",
            subtype="missing_decision",
            confidence=0.7,
            suggested_action="检查闸门服务是否被调用",
            evidence={"candidates": candidate_count},
        )

    if trace.gate.verdict is GateVerdict.NONE:
        return Attribution(
            stage="gate",
            subtype="refused",
            confidence=0.65,
            suggested_action="抽样复核是否误拒；检查证据覆盖与闸门阈值",
            evidence={
                "candidates": candidate_count,
                "confidence": trace.gate.confidence,
                "missing_facts": trace.gate.missing_facts,
            },
        )

    if not trace.answer:
        return Attribution(
            stage="generation",
            subtype="empty_answer",
            confidence=0.8,
            suggested_action="检查生成服务与 prompt",
            evidence={"candidates": candidate_count},
        )

    check = check_citations(trace.answer, trace.citations)
    if check.unknown:
        return Attribution(
            stage="citation",
            subtype="unknown_index",
            confidence=0.85,
            suggested_action="检查引用编号分配与生成 prompt",
            evidence={"used": check.used, "unknown": check.unknown},
        )
    if not check.used:
        return Attribution(
            stage="citation",
            subtype="missing_citation",
            confidence=0.8,
            suggested_action="要求生成结果必须引用证据编号",
            evidence={"citations": len(trace.citations)},
        )

    if trace.gate.verdict is GateVerdict.PARTIAL:
        return Attribution(
            stage="gate",
            subtype="partial_answer",
            confidence=0.5,
            suggested_action="补证据或接受部分回答，并记录缺口",
            evidence={
                "candidates": candidate_count,
                "missing_facts": trace.gate.missing_facts,
            },
        )

    return Attribution(
        stage="answer",
        subtype="ok",
        confidence=0.5,
        suggested_action="无需处理",
        evidence={"candidates": candidate_count, "used_citations": check.used},
    )


__all__ = ["Attribution", "attribute_trace"]
