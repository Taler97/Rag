"""答案 claim 级引用支持：用 NLI 判断“证据是否蕴含这句话”。

输入是生成答案、后端分配的 citations 和证据正文；输出逐句 support，供在线响应、
trace 与离线评测共用。没有引用的句子不会被默认当成“被支持”，而是标成
``unattributed``，避免把“有引用”误当成“引用支持”。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from rag.analysis.scope import ScopeRelation, classify_pair
from rag.core.contracts import (
    AnswerSupport,
    Citation,
    ClaimSupport,
    Evidence,
)
from rag.providers.nli import NliClient, NliLabel

_CITATION_RE = re.compile(r"\[(\d+)\]")
_CLAIM_RE = re.compile(r"[^。！？；!?;\n]+[。！？；!?;]?[ \t]*(?:\[\d+\][ \t]*)*")
_SCOPE_MISMATCH = {
    ScopeRelation.QUERY_NARROWER,
    ScopeRelation.QUERY_BROADER,
    ScopeRelation.SIBLING,
    ScopeRelation.UNRELATED,
}


def split_claims(answer: str, *, max_claims: int = 20) -> list[str]:
    """按中英文句末标点和换行切 claim；去掉纯引用和过短片段。"""
    claims: list[str] = []
    seen: set[str] = set()
    for match in _CLAIM_RE.finditer(answer or ""):
        claim = match.group(0).strip()
        if len(claim) < 4 or not re.search(r"[\w\u4e00-\u9fff]", claim):
            continue
        cleaned = _CITATION_RE.sub("", claim).strip()
        if len(cleaned) < 4 or cleaned in seen:
            continue
        seen.add(cleaned)
        claims.append(claim[:500])
        if len(claims) >= max_claims:
            break
    return claims


def _citation_indices(claim: str) -> list[int]:
    return [int(match.group(1)) for match in _CITATION_RE.finditer(claim)]


def check_answer_support(
    nli: NliClient,
    answer: str,
    citations: list[Citation],
    evidence: Iterable[Evidence],
    *,
    threshold: float = 0.5,
    max_claims: int = 20,
) -> AnswerSupport:
    """逐 claim 调 NLI；没有引用或引用的 chunk 不在 evidence 中时标 unattributed。"""
    citation_by_index = {citation.index: citation for citation in citations}
    evidence_by_chunk = {item.chunk_id: item for item in evidence}
    claims = split_claims(answer, max_claims=max_claims)
    if not claims:
        return AnswerSupport(
            supported=False,
            support_rate=0.0,
            coverage=0.0,
            claims=[],
            threshold=threshold,
        )

    pending: list[tuple[str, list[int], list[str], bool, str]] = []
    for claim in claims:
        indices = _citation_indices(claim)
        cited = [citation_by_index[index] for index in indices if index in citation_by_index]
        chunk_ids = [citation.chunk_id for citation in cited]
        texts = [evidence_by_chunk[cid].text for cid in chunk_ids if cid in evidence_by_chunk]
        scope_skip = False
        scope_relation = ""
        if texts:
            decision = classify_pair(claim, "\n".join(texts)[:2000])
            if (
                decision.query.predicate != "unknown"
                and decision.evidence.predicate != "unknown"
                and decision.relation in _SCOPE_MISMATCH
            ):
                scope_skip = True
                scope_relation = decision.relation.value
        pending.append(
            (
                claim,
                [citation.index for citation in cited],
                chunk_ids,
                scope_skip,
                scope_relation,
            )
        )

    pairs: list[tuple[str, str]] = []
    pair_positions: list[int] = []
    for position, (claim, _, chunk_ids, scope_skip, _) in enumerate(pending):
        if scope_skip:
            continue
        texts = [evidence_by_chunk[cid].text for cid in chunk_ids if cid in evidence_by_chunk]
        if not texts:
            continue
        premise = "\n".join(texts)[:2000]
        hypothesis = _CITATION_RE.sub("", claim).strip()[:500]
        pairs.append((premise, hypothesis))
        pair_positions.append(position)

    results = nli.classify(pairs) if pairs else []
    by_position = {
        position: result
        for position, result in zip(pair_positions, results, strict=True)
    }

    claim_results: list[ClaimSupport] = []
    for position, (claim, indices, chunk_ids, scope_skip, _) in enumerate(pending):
        hypothesis = _CITATION_RE.sub("", claim).strip()[:500]
        if scope_skip:
            claim_results.append(
                ClaimSupport(
                    claim=hypothesis,
                    citation_indices=indices,
                    evidence_chunk_ids=chunk_ids,
                    label="scope_mismatch",
                )
            )
            continue
        result = by_position.get(position)
        if result is None:
            claim_results.append(
                ClaimSupport(
                    claim=hypothesis,
                    citation_indices=indices,
                    evidence_chunk_ids=chunk_ids,
                    label="unattributed" if not indices else "missing_evidence",
                )
            )
            continue
        entailment = float(result.scores.get(NliLabel.ENTAILMENT.value, 0.0))
        contradiction = float(result.scores.get(NliLabel.CONTRADICTION.value, 0.0))
        supported = result.label is NliLabel.ENTAILMENT and entailment >= threshold
        claim_results.append(
            ClaimSupport(
                claim=hypothesis,
                citation_indices=indices,
                evidence_chunk_ids=chunk_ids,
                label=result.label.value,
                entailment=round(entailment, 6),
                contradiction=round(contradiction, 6),
                supported=supported,
            )
        )

    total = len(claim_results)
    supported_n = sum(1 for item in claim_results if item.supported)
    cited_n = sum(1 for item in claim_results if item.citation_indices)
    contradicted_n = sum(
        1
        for item in claim_results
        if item.label == NliLabel.CONTRADICTION.value and item.contradiction >= threshold
    )
    support_rate = supported_n / total if total else 0.0
    return AnswerSupport(
        supported=support_rate >= 0.5 and contradicted_n == 0,
        support_rate=round(support_rate, 6),
        coverage=round(cited_n / total, 6) if total else 0.0,
        claims=claim_results,
        unsupported_claims=total - supported_n,
        contradicted_claims=contradicted_n,
        threshold=threshold,
    )


__all__ = ["check_answer_support", "split_claims"]
