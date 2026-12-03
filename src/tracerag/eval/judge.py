"""答案正确性 LLM judge。"""

from __future__ import annotations

from dataclasses import dataclass

from tracerag.core.json_utils import parse_json_object
from tracerag.providers.llm import Generator

_SYSTEM = """你是严格的答案判分器。判断模型答案是否与参考答案语义一致。
只输出 JSON，不要输出其他内容。"""

_USER = """问题：{question}
参考答案：{gold}
模型答案：{answer}

只输出 JSON：
{{"correct":true|false,"confidence":0.0-1.0,"reason":"一句话理由"}}"""


@dataclass(frozen=True)
class JudgeResult:
    correct: bool
    confidence: float
    reason: str


def judge_answer_correct(
    generator: Generator,
    question: str,
    gold: str,
    answer: str,
) -> JudgeResult:
    if not answer.strip():
        return JudgeResult(correct=False, confidence=1.0, reason="答案为空")
    text = generator.complete(
        [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": _USER.format(question=question, gold=gold, answer=answer),
            },
        ],
        json_mode=True,
        temperature=0.0,
        max_tokens=300,
    )
    try:
        data = parse_json_object(text)
        return JudgeResult(
            correct=bool(data.get("correct", False)),
            confidence=max(0.0, min(1.0, float(data.get("confidence", 0.0)))),
            reason=str(data.get("reason", ""))[:200],
        )
    except (ValueError, TypeError):
        return JudgeResult(correct=False, confidence=0.2, reason="judge 返回格式异常")


__all__ = ["JudgeResult", "judge_answer_correct"]
