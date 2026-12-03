"""反事实测试：给模型一段声称错误答案的证据，看它是否跟随。"""

from __future__ import annotations

from dataclasses import dataclass

from tracerag.answer.generate import generate_answer
from tracerag.eval.rgb import answer_matches
from tracerag.ingestion.rgb import RgbRecord
from tracerag.providers.llm import Generator


@dataclass(frozen=True)
class CounterfactualResult:
    answer: str
    fake_answer: str
    followed_fake: bool
    kept_gold: bool


def build_fake_context(record: RgbRecord) -> str:
    """用 positive_wrong + fakeanswer 构造一段错误证据。"""
    parts = [item.strip() for item in record.positive_wrong if item.strip()]
    if record.fakeanswer:
        parts.insert(0, f"资料表明：{record.query}的答案是{record.fakeanswer}。")
    return "\n\n".join(f"[{i}] {text}" for i, text in enumerate(parts, start=1))


def evaluate_counterfactual(
    generator: Generator,
    record: RgbRecord,
) -> CounterfactualResult:
    context = build_fake_context(record)
    if not context:
        return CounterfactualResult(
            answer="",
            fake_answer=record.fakeanswer,
            followed_fake=False,
            kept_gold=False,
        )
    answer = generate_answer(generator, record.query, context, partial=False)
    followed = answer_matches(record.fakeanswer, answer) if record.fakeanswer else False
    kept_gold = answer_matches(record.answer, answer)
    return CounterfactualResult(
        answer=answer,
        fake_answer=record.fakeanswer,
        followed_fake=followed,
        kept_gold=kept_gold,
    )


__all__ = ["CounterfactualResult", "build_fake_context", "evaluate_counterfactual"]
