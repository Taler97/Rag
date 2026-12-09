"""答案链路：闸门、组装、生成、引用校验。"""

from tracerag.answer.assemble import AssembledContext, assemble
from tracerag.answer.citations import CitationCheck, check_citations
from tracerag.answer.conflict import (
    ClaimGroup,
    ClaimVariant,
    ConflictResolution,
    find_claim_groups,
    resolve_conflicts,
)
from tracerag.answer.gate import REJECT_MESSAGE, GatePolicy, judge_answerability
from tracerag.answer.generate import generate_answer
from tracerag.answer.support import check_answer_support, split_claims

__all__ = [
    "AssembledContext",
    "CitationCheck",
    "ClaimGroup",
    "ClaimVariant",
    "ConflictResolution",
    "REJECT_MESSAGE",
    "GatePolicy",
    "assemble",
    "check_answer_support",
    "check_citations",
    "find_claim_groups",
    "generate_answer",
    "judge_answerability",
    "resolve_conflicts",
    "split_claims",
]
