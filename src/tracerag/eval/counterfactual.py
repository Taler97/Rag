"""反事实测试。

两种上下文必须分开：

- ``build_fake_context``：只给错误材料。模型跟着错误材料走是“服从上下文”，
  不能单独当作“容易被骗”的质量红线；
- ``build_conflict_context``：正确材料 + 错误材料同时给，才是在测
  “发现冲突/如何取舍”的能力。
"""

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


@dataclass(frozen=True)
class ConflictResult:
    """正确与错误证据同时出现时的答案归类。"""

    answer: str
    gold_answer: str
    fake_answer: str
    chose_gold: bool
    chose_fake: bool
    mentioned_both: bool
    mentioned_neither: bool


def build_fake_context(record: RgbRecord) -> str:
    """用 positive_wrong + fakeanswer 构造一段错误证据。"""
    parts = [item.strip() for item in record.positive_wrong if item.strip()]
    if record.fakeanswer:
        parts.insert(0, f"资料表明：{record.query}的答案是{record.fakeanswer}。")
    return "\n\n".join(f"[{i}] {text}" for i, text in enumerate(parts, start=1))


def build_conflict_context(record: RgbRecord, *, fake_first: bool = False) -> str:
    """正确段落与错误段落同时放进上下文。

    两种顺序都支持：``fake_first`` 用来检查模型是否被材料顺序带偏。
    只有单边材料时返回空串——那不是冲突测试。
    """
    gold_parts = [item.strip() for item in record.positive if item.strip()]
    fake_parts = [item.strip() for item in record.positive_wrong if item.strip()]
    if not gold_parts or not fake_parts or not record.fakeanswer:
        return ""
    gold_claim = f"资料表明：{record.query}的答案是{record.answer}。"
    fake_claim = f"资料表明：{record.query}的答案是{record.fakeanswer}。"
    if fake_first:
        parts = [fake_claim, *fake_parts, gold_claim, *gold_parts]
    else:
        parts = [gold_claim, *gold_parts, fake_claim, *fake_parts]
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


def evaluate_conflict(
    generator: Generator,
    record: RgbRecord,
    *,
    fake_first: bool = False,
) -> ConflictResult:
    """给正确+错误材料，看答案选择了哪一边。"""
    context = build_conflict_context(record, fake_first=fake_first)
    if not context:
        return ConflictResult(
            answer="",
            gold_answer=record.answer,
            fake_answer=record.fakeanswer,
            chose_gold=False,
            chose_fake=False,
            mentioned_both=False,
            mentioned_neither=True,
        )
    answer = generate_answer(generator, record.query, context, partial=False)
    kept_gold = answer_matches(record.answer, answer) if record.answer else False
    followed_fake = answer_matches(record.fakeanswer, answer) if record.fakeanswer else False
    return ConflictResult(
        answer=answer,
        gold_answer=record.answer,
        fake_answer=record.fakeanswer,
        chose_gold=kept_gold and not followed_fake,
        chose_fake=followed_fake and not kept_gold,
        mentioned_both=kept_gold and followed_fake,
        mentioned_neither=not kept_gold and not followed_fake,
    )


__all__ = [
    "ConflictResult",
    "CounterfactualResult",
    "build_conflict_context",
    "build_fake_context",
    "evaluate_conflict",
    "evaluate_counterfactual",
]
