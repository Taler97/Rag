"""可答性闸门：独立于检索分数的证据充分性判断。"""

from __future__ import annotations

import json
import re
from typing import Any

from tracerag.core.contracts import Evidence, GateDecision, GateVerdict
from tracerag.providers.llm import Generator

REJECT_MESSAGE = "根据当前资料无法回答这个问题。"

_SYSTEM = """你是检索问答系统的可答性判定器。只判断给定证据是否足以回答问题，
不要使用证据之外的常识。输出 JSON，不要输出其他内容。"""

_USER = """问题：{query}

证据：
{evidence}

请判断：
- full：证据覆盖了回答问题所需的全部关键事实
- partial：证据只覆盖一部分，或需要谨慎限定
- none：证据不足以回答

只输出 JSON：
{{"verdict":"full|partial|none","confidence":0.0-1.0,
 "covered_facts":["..."],"missing_facts":["..."]}}"""


def _compact_evidence(evidence: list[Evidence], limit: int = 5) -> str:
    parts: list[str] = []
    for index, item in enumerate(evidence[:limit], start=1):
        body = (item.parent_text or item.text).strip().replace("\n", " ")
        parts.append(f"[{index}] 页 {item.page_from}-{item.page_to}: {body[:1400]}")
    return "\n".join(parts)


def _parse_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("judge 未返回 JSON")
    return json.loads(cleaned[start : end + 1])


def judge_answerability(
    generator: Generator,
    query: str,
    evidence: list[Evidence],
    *,
    threshold: float = 0.55,
) -> GateDecision:
    if not evidence:
        return GateDecision(
            verdict=GateVerdict.NONE,
            confidence=0.0,
            missing_facts=["没有召回任何证据"],
        )

    text = generator.complete(
        [
            {"role": "system", "content": _SYSTEM},
            {
                "role": "user",
                "content": _USER.format(
                    query=query, evidence=_compact_evidence(evidence)
                ),
            },
        ],
        json_mode=True,
        temperature=0.0,
        max_tokens=500,
    )
    try:
        data = _parse_json(text)
        verdict = GateVerdict(str(data.get("verdict", "partial")).lower())
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0.0))))
        covered = [str(x) for x in data.get("covered_facts", [])][:10]
        missing = [str(x) for x in data.get("missing_facts", [])][:10]
    except (ValueError, TypeError):
        return GateDecision(
            verdict=GateVerdict.PARTIAL,
            confidence=0.3,
            missing_facts=["judge 返回格式异常，按部分回答处理"],
        )

    if verdict is GateVerdict.FULL and confidence < threshold:
        verdict = GateVerdict.PARTIAL
    return GateDecision(
        verdict=verdict,
        confidence=confidence,
        covered_facts=covered,
        missing_facts=missing,
    )


__all__ = ["REJECT_MESSAGE", "judge_answerability"]
