"""回答质量回归夹具：把"曾经踩过的坑"变成可复跑的断言。

四类问题各自对应一个 ``class``：

| class | 断言 | 不需要模型 |
|---|---|---|
| ``truncation`` | 判定器**看到的证据**必须包含关键句 | ✅ 纯函数 |
| ``refusal`` | 该拒的拒（``none``）、该答的答（``full``/``partial``） | ❌ 要 LLM |
| ``wrong-answer`` | 答案必须包含关键事实 | ❌ 要 LLM |
| ``missing-citation`` | 至少一条引用，且引用校验通过 | ❌ 要 LLM |

``truncation`` 单独拎出来是因为它**不需要模型**：判定器看到什么完全由证据格式化决定，
所以这一类可以放进 CI 跑，而其余三类只能在有模型与语料的环境里跑。

用例文件是 JSONL，一行一个（见 ``bench/regress/cases.jsonl``）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from psycopg import Connection

from tracerag.answer.assemble import assemble
from tracerag.answer.citations import check_citations
from tracerag.answer.gate import (
    REJECT_MESSAGE,
    GatePolicy,
    _format_evidence,
    judge_answerability,
)
from tracerag.answer.generate import generate_answer
from tracerag.core.config import Settings
from tracerag.providers.embedding import Embedder
from tracerag.providers.llm import Generator
from tracerag.providers.rerank import Reranker
from tracerag.retrieval import retrieve

CLASSES = ("truncation", "refusal", "wrong-answer", "missing-citation")


@dataclass(frozen=True)
class Case:
    id: str
    klass: str
    query: str
    expect_verdicts: tuple[str, ...] = ()
    must_contain: tuple[str, ...] = ()
    must_evidence_contain: tuple[str, ...] = ()
    must_cite: bool = False

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> Case:
        klass = str(row.get("class", "")).strip()
        if klass not in CLASSES:
            raise ValueError(f"未知的 class: {klass!r}；可选 {CLASSES}")
        return cls(
            id=str(row["id"]),
            klass=klass,
            query=str(row["query"]),
            expect_verdicts=tuple(row.get("expect_verdict") or ()),
            must_contain=tuple(row.get("must_contain") or ()),
            must_evidence_contain=tuple(row.get("must_evidence_contain") or ()),
            must_cite=bool(row.get("must_cite", False)),
        )


@dataclass
class CaseResult:
    case_id: str
    klass: str
    ok: bool
    verdict: str = ""
    reasons: list[str] = field(default_factory=list)


def load_cases(path: Path) -> list[Case]:
    rows = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("//")
    ]
    return [Case.from_row(row) for row in rows]


def check_evidence(case: Case, evidence_text: str) -> list[str]:
    """``truncation`` 类：判定器看到的证据里必须有这些片段。"""
    return [
        f"判定器证据缺少：{phrase}"
        for phrase in case.must_evidence_contain
        if phrase not in evidence_text
    ]


def run_case(
    conn: Connection[dict],
    *,
    settings: Settings,
    embedder: Embedder,
    reranker: Reranker | None,
    generator: Generator | None,
    case: Case,
    top_k: int = 8,
) -> CaseResult:
    retrieval = retrieve(
        conn, query=case.query, embedder=embedder, reranker=reranker, settings=settings, top_k=top_k
    )
    evidence = retrieval.evidence

    if case.klass == "truncation":
        # 不需要模型：只看证据格式化后还剩什么
        text = _format_evidence(
            evidence,
            max_items=settings.gate.evidence_max_items,
            budget_tokens=settings.gate.evidence_budget_tokens,
            query=case.query,
        )
        reasons = check_evidence(case, text)
        return CaseResult(case.id, case.klass, not reasons, "n/a", reasons)

    if generator is None:
        return CaseResult(case.id, case.klass, False, "n/a", ["没有可用的 LLM，跳过判定类用例"])

    gate = judge_answerability(
        generator,
        case.query,
        evidence,
        policy=GatePolicy.from_config(settings.gate),
        max_items=settings.gate.evidence_max_items,
        budget_tokens=settings.gate.evidence_budget_tokens,
    )
    verdict = gate.verdict.value
    problems: list[str] = []
    if case.expect_verdicts and verdict not in case.expect_verdicts:
        problems.append(f"verdict={verdict}，期望 {list(case.expect_verdicts)}")

    if verdict == "none":
        if case.must_cite:
            problems.append("判为拒答，无法满足 must_cite")
        return CaseResult(case.id, case.klass, not problems, verdict, problems)

    assembled = assemble(
        evidence,
        budget_tokens=settings.retrieval.context_budget,
        max_items=settings.retrieval.max_items,
    )
    answer = generate_answer(
        generator, case.query, assembled.text, partial=verdict == "partial"
    )
    if answer == REJECT_MESSAGE:
        problems.append("生成阶段拒答（判定为可答却输出拒答）")
        return CaseResult(case.id, case.klass, False, verdict, problems)

    for phrase in case.must_contain:
        if phrase not in answer:
            problems.append(f"答案缺少：{phrase}")

    check = check_citations(answer, assembled.citations)
    if case.must_cite and not assembled.citations:
        problems.append("没有任何引用")
    if case.must_cite and not check.ok:
        problems.append(f"引用校验失败：used={check.used} unknown={check.unknown}")

    return CaseResult(case.id, case.klass, not problems, verdict, problems)


__all__ = [
    "CLASSES",
    "Case",
    "CaseResult",
    "check_evidence",
    "load_cases",
    "run_case",
]
