"""可答性闸门：独立于检索分数的证据充分性判断。

Phase 1 起改成“结构化判定 + 策略层”：

- 判定器先拆要素、再核对证据，输出 decision / required / covered / missing / conflict；
- ``decision`` 是主信号，``confidence`` 只作 telemetry，不再当概率阈值；
- 策略层决定 partial 答不答、冲突答不答、judge 失败怎么放行。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from tracerag.chunking import estimate_tokens, truncate_tokens
from tracerag.core.contracts import Evidence, GateDecision, GateVerdict
from tracerag.providers.llm import Generator

REJECT_MESSAGE = "根据当前资料无法回答这个问题。"

_SYSTEM = """你是检索问答系统的证据判定器。只判断给定证据是否足以回答问题，
不要使用证据之外的常识。输出 JSON，不要输出其他内容。"""

_USER = """问题：{query}

证据：
{evidence}

判定步骤：
1. 先从问题拆出回答所需的要素：实体、数值、条件、时间、比较维度等，写入 required。
2. 再逐项检查证据是否明确给出，把确实找到的写入 covered；需要推理、跨段拼接或依赖常识的不算。
3. decision 由覆盖情况决定：
   - full：required 全部被 covered，且没有歧义；
   - partial：问题包含多个要素，片段直接、明确地回答了其中一部分；
   - none：覆盖为空，或只是同一主题。
4. 如果证据之间互相矛盾，conflict.present=true，并把冲突的片段编号写进 pairs。

补充规则：
- 仅仅提到同一主题、提供背景、给出相邻结论，都判 none，不要判 partial；
- partial 必须在 missing 中列出未覆盖的要素；missing 为空时只能判 full 或 none。

只输出 JSON：
{{"decision":"full|partial|none",
  "required":["回答所需的要素"],
  "covered":[{{"fact":"要素","evidence":[1,2]}}],
  "missing":["缺少的要素"],
  "conflict":{{"present":false,"pairs":[]}}}}"""


@dataclass(frozen=True)
class GatePolicy:
    """把“判定”映射成产品行为；不含任何语料规则。"""

    response_mode: str = "balanced"
    refuse_on_conflict: bool = False
    degraded_action: str = "answer"
    partial_min_coverage: float = 0.0

    def __post_init__(self) -> None:
        if self.response_mode not in {"strict", "balanced", "helpful"}:
            raise ValueError(f"未知 gate.response_mode: {self.response_mode}")
        if self.degraded_action not in {"answer", "refuse"}:
            raise ValueError(f"未知 gate.degraded_action: {self.degraded_action}")
        if not 0.0 <= self.partial_min_coverage <= 1.0:
            raise ValueError("gate.partial_min_coverage 必须在 0..1")

    @classmethod
    def from_config(cls, cfg: Any) -> GatePolicy:
        return cls(
            response_mode=str(getattr(cfg, "response_mode", "balanced")),
            refuse_on_conflict=bool(getattr(cfg, "refuse_on_conflict", False)),
            degraded_action=str(getattr(cfg, "degraded_action", "answer")),
            partial_min_coverage=float(getattr(cfg, "partial_min_coverage", 0.0)),
        )

    def apply(self, decision: GateDecision) -> GateDecision:
        if decision.degraded and self.degraded_action == "refuse":
            return decision.model_copy(
                update={
                    "verdict": GateVerdict.NONE,
                    "missing_facts": [*decision.missing_facts, "判定器不可用，按策略拒答"],
                }
            )
        if decision.conflict and self.refuse_on_conflict:
            return decision.model_copy(
                update={
                    "verdict": GateVerdict.NONE,
                    "missing_facts": [*decision.missing_facts, "证据之间存在冲突"],
                }
            )
        if decision.verdict is GateVerdict.PARTIAL:
            # 判定器偶尔给 partial 却漏填 missing。不要据此升级成拒答：
            # 这类样本往往 required 已全部覆盖（L3 上 19/100），拒掉会直接把
            # “能答”变成“拒答”。保留 partial，由生成层加“只覆盖部分”的提示。
            total = len(decision.required_facts) or 1
            coverage = len(decision.covered_facts) / total
            if coverage < self.partial_min_coverage:
                return decision.model_copy(
                    update={
                        "verdict": GateVerdict.NONE,
                        "missing_facts": [
                            *decision.missing_facts,
                            f"要素覆盖率 {coverage:.2f} 低于 {self.partial_min_coverage:.2f}",
                        ],
                    }
                )
        if self.response_mode == "strict" and decision.verdict is GateVerdict.PARTIAL:
            return decision.model_copy(
                update={
                    "verdict": GateVerdict.NONE,
                    "missing_facts": [*decision.missing_facts, "strict 模式：证据只覆盖一部分"],
                }
            )
        return decision


def _truncate(text: str, budget: int) -> str:
    return truncate_tokens(text or "", max(1, budget))


_SENTENCE_SPLIT = re.compile(r"(?<=[。！？；!?;\n])")


def _query_grams(query: str) -> set[str]:
    """查询的字符二元组，用来挑"跟问题有关"的句子；不依赖分词与语料。"""
    compact = re.sub(r"\s+", "", query or "")
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[i : i + 2] for i in range(len(compact) - 1)}


def _select_relevant(text: str, budget: int, query: str) -> str:
    """把超预算的证据压到预算内，但**不是掐头**。

    长块里"答案句"未必在开头。纯截断会把它整句丢掉，判定器于是判"证据不足"——
    实测《刑法》第二十条（正当防卫）就丢在 695 字块的第 426 字处。

    规则：按句切分 → 与问题的字符重叠度高的句子优先保留 → 仍有余量再用开头句子补足，
    并保留块的第一个句子（通常含章节/条号）。纯文本统计，不看语料。
    """
    if estimate_tokens(text) <= budget:
        return text

    sentences = [s for s in _SENTENCE_SPLIT.split(text) if s.strip()]
    if len(sentences) <= 1:
        return _truncate(text, budget)

    grams = _query_grams(query)
    scored = []
    for index, sentence in enumerate(sentences):
        compact = re.sub(r"\s+", "", sentence)
        overlap = sum(
            1 for i in range(max(0, len(compact) - 1)) if compact[i : i + 2] in grams
        )
        scored.append((overlap, index, sentence))

    kept: list[int] = [0]
    used = estimate_tokens(sentences[0])
    partial: str | None = None
    for overlap, index, sentence in sorted(scored, key=lambda x: (-x[0], x[1])):
        if index in kept or overlap <= 0:
            continue
        cost = estimate_tokens(sentence)
        if used + cost > budget:
            # 最高分的句子放不下时截断它，而不是跳过——否则会把答案句换成次相关句
            room = budget - used
            if partial is None and room >= 40:
                partial = _truncate(sentence, room)
            continue
        kept.append(index)
        used += cost
    if len(kept) == 1:
        return partial or _truncate(text, budget)

    kept.sort()
    body = "…".join(sentences[index] for index in kept)
    if partial:
        body = f"{body}…{partial}"
    return body


def _format_evidence(
    evidence: list[Evidence],
    *,
    max_items: int = 8,
    budget_tokens: int = 3000,
    query: str = "",
) -> str:
    """按总 token 预算格式化全部证据；子块优先，父块只补剩余预算。"""
    items = evidence[:max_items]
    if not items:
        return ""
    per_item = max(100, budget_tokens // len(items))
    blocks: list[str] = []
    used = 0
    for index, item in enumerate(items, start=1):
        section = " > ".join(item.section_path) or "(无章节)"
        locator = f"｜页：{item.page_from}-{item.page_to}" if item.page_to >= 1 else ""
        header = f"[{index}] 章节：{section}{locator}\n"
        body_budget = max(60, per_item - estimate_tokens(header))
        body = _select_relevant(
            item.text.strip().replace("\n", " "), body_budget, query
        )
        remaining = budget_tokens - used - estimate_tokens(header) - estimate_tokens(body)
        parent = (item.parent_text or "").strip().replace("\n", " ")
        if parent and remaining > 80:
            supplement = _truncate(parent, min(remaining, max(80, per_item // 2)))
            body = f"{body}\n[上下文] {supplement}"
        block = header + body
        blocks.append(block)
        used += estimate_tokens(block)
    return "\n\n".join(blocks)


def _parse_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("judge 未返回 JSON")
    return json.loads(cleaned[start : end + 1])


def _as_fact(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("fact") or value.get("text") or "").strip()
    return str(value).strip()


def _as_pairs(value: Any) -> list[list[int]]:
    pairs: list[list[int]] = []
    if not isinstance(value, list):
        return pairs
    for pair in value:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        if all(isinstance(item, int) for item in pair):
            pairs.append([int(pair[0]), int(pair[1])])
    return pairs


def _decision_from_payload(data: dict[str, Any]) -> GateDecision:
    raw = str(data.get("decision") or data.get("verdict") or "").strip().lower()
    mapping = {
        "full": GateVerdict.FULL,
        "answerable": GateVerdict.FULL,
        "partial": GateVerdict.PARTIAL,
        "none": GateVerdict.NONE,
        "unanswerable": GateVerdict.NONE,
    }
    if raw not in mapping:
        raise ValueError(f"未知 decision: {raw}")
    required = [_as_fact(item) for item in data.get("required") or []]
    covered = [_as_fact(item) for item in data.get("covered") or []]
    missing = [_as_fact(item) for item in data.get("missing") or []]
    conflict = data.get("conflict")
    if isinstance(conflict, dict):
        present = bool(conflict.get("present"))
        pairs = _as_pairs(conflict.get("pairs"))
    else:
        present = bool(conflict)
        pairs = []
    confidence = 0.0
    if isinstance(data.get("confidence"), (int, float)):
        confidence = max(0.0, min(1.0, float(data["confidence"])))
    return GateDecision(
        verdict=mapping[raw],
        confidence=confidence,
        required_facts=[item for item in required if item][:10],
        covered_facts=[item for item in covered if item][:12],
        missing_facts=[item for item in missing if item][:10],
        conflict=present,
        conflict_pairs=pairs[:5],
    )


def judge_answerability(
    generator: Generator,
    query: str,
    evidence: list[Evidence],
    *,
    threshold: float | None = None,
    policy: GatePolicy | None = None,
    max_items: int = 8,
    budget_tokens: int = 3000,
) -> GateDecision:
    """结构化判定；``threshold`` 仅为兼容旧调用保留，已不参与决策。"""
    if not evidence:
        return GateDecision(
            verdict=GateVerdict.NONE,
            confidence=0.0,
            missing_facts=["没有召回任何证据"],
        )

    try:
        text = generator.complete(
            [
                {"role": "system", "content": _SYSTEM},
                {
                    "role": "user",
                    "content": _USER.format(
                        query=query,
                        evidence=_format_evidence(
                            evidence,
                            max_items=max_items,
                            budget_tokens=budget_tokens,
                            query=query,
                        ),
                    ),
                },
            ],
            json_mode=True,
            temperature=0.0,
            max_tokens=800,
        )
        decision = _decision_from_payload(_parse_json(text))
    except Exception:  # noqa: BLE001 - 判定失败必须 fail-open，并显式标 degraded
        decision = GateDecision(
            verdict=GateVerdict.PARTIAL,
            confidence=0.0,
            missing_facts=["judge_unavailable"],
            degraded=True,
        )
    return policy.apply(decision) if policy is not None else decision


__all__ = [
    "GatePolicy",
    "REJECT_MESSAGE",
    "judge_answerability",
]
