"""归因反事实执行器：把 trace + gold 变成可判定的阶段结论。

只做 development-guide §10.3 的低成本消融：

1. 当前答案是否正确（gold answer 判分）；
2. 只给 gold 证据能否答对（区分生成 vs 检索）；
3. 关闭 rerank、按 dense 顺序能否答对（区分排序 vs 召回）；
4. gold 证据下闸门是否仍拒答（区分闸门误拒）。

不做 k=200 全库重跑：trace 只保存本次召回集，扩库重跑需要重建索引，不属于单条归因。
"""

from __future__ import annotations

from dataclasses import replace

from psycopg import Connection

from tracerag.answer.assemble import assemble
from tracerag.answer.gate import judge_answerability
from tracerag.answer.generate import generate_answer
from tracerag.core.contracts import Evidence, TraceRecord
from tracerag.eval.attribution import Attribution, attribute_trace
from tracerag.eval.judge import judge_answer_correct
from tracerag.providers.llm import Generator
from tracerag.store.search import fetch_chunks


def _context(evidences: list[Evidence], *, max_items: int, budget_tokens: int) -> str:
    return assemble(evidences, max_items=max_items, budget_tokens=budget_tokens).text


def _ordered(values: list[Evidence], ids: list[str]) -> list[Evidence]:
    by_id = {item.chunk_id: item for item in values}
    return [by_id[chunk_id] for chunk_id in ids if chunk_id in by_id]


def attribute_trace_deep(
    conn: Connection[dict],
    trace: TraceRecord,
    *,
    generator: Generator,
    gold_chunk_ids: list[str],
    gold_answer: str | None = None,
    gate_threshold: float = 0.55,
    max_items: int = 8,
    budget_tokens: int = 6000,
) -> Attribution:
    """执行反事实阶梯并返回归因；LLM 失败不会伪造结论，会写入 errors。"""
    gold_ids = [chunk_id for chunk_id in gold_chunk_ids if chunk_id]
    gold_map = fetch_chunks(conn, gold_ids)
    gold_evidence = _ordered(list(gold_map.values()), gold_ids)
    candidate_ids = [
        str(item.get("chunk_id"))
        for item in trace.candidates
        if isinstance(item, dict) and item.get("chunk_id")
    ]
    candidate_map = fetch_chunks(conn, candidate_ids)

    counterfactual: dict[str, object] = {
        "oracle_answer": None,
        "rerank_off_answer": None,
        "gate_with_gold": None,
        "errors": [],
    }
    errors: list[str] = []

    answer_correct: bool | None = None
    if gold_answer and trace.answer:
        try:
            answer_correct = judge_answer_correct(
                generator, trace.query, gold_answer, trace.answer
            ).correct
        except (RuntimeError, ValueError) as exc:
            errors.append(f"judge_current: {type(exc).__name__}: {exc}")

    oracle_correct: bool | None = None
    if gold_answer and gold_evidence:
        try:
            oracle_answer = _context(
                gold_evidence, max_items=max_items, budget_tokens=budget_tokens
            )
            generated = generate_answer(generator, trace.query, oracle_answer)
            counterfactual["oracle_answer"] = generated
            oracle_correct = judge_answer_correct(
                generator, trace.query, gold_answer, generated
            ).correct
        except (RuntimeError, ValueError) as exc:
            errors.append(f"oracle: {type(exc).__name__}: {exc}")

    rerank_off_correct: bool | None = None
    if gold_answer and candidate_map:
        dense_order = sorted(
            candidate_map.values(),
            key=lambda item: item.vec_score if item.vec_score is not None else 0.0,
            reverse=True,
        )[:max_items]
        if dense_order:
            try:
                context = _context(dense_order, max_items=max_items, budget_tokens=budget_tokens)
                generated = generate_answer(generator, trace.query, context)
                counterfactual["rerank_off_answer"] = generated
                rerank_off_correct = judge_answer_correct(
                    generator, trace.query, gold_answer, generated
                ).correct
            except (RuntimeError, ValueError) as exc:
                errors.append(f"rerank_off: {type(exc).__name__}: {exc}")

    gate_with_gold = None
    if gold_evidence:
        try:
            decision = judge_answerability(
                generator, trace.query, gold_evidence, threshold=gate_threshold
            )
            gate_with_gold = decision.verdict
            counterfactual["gate_with_gold"] = decision.verdict.value
        except (RuntimeError, ValueError) as exc:
            errors.append(f"gate_with_gold: {type(exc).__name__}: {exc}")

    result = attribute_trace(
        trace,
        gold_chunk_ids=gold_ids,
        answer_correct=answer_correct,
        oracle_answer_correct=oracle_correct,
        rerank_off_answer_correct=rerank_off_correct,
        gate_with_gold=gate_with_gold,
    )
    counterfactual["errors"] = errors
    return replace(result, evidence={**result.evidence, "counterfactual": counterfactual})


__all__ = ["attribute_trace_deep"]
