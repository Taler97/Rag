"""答案链路：闸门、组装、生成、引用校验。"""

from rag.answer.assemble import AssembledContext, assemble
from rag.answer.citations import CitationCheck, check_citations
from rag.answer.conflict import (
    ClaimGroup,
    ClaimVariant,
    ConflictResolution,
    find_claim_groups,
    resolve_conflicts,
)
from rag.answer.gate import REJECT_MESSAGE, judge_answerability
from rag.answer.generate import generate_answer
from rag.answer.support import check_answer_support, split_claims

__all__ = [
    "AssembledContext",
    "CitationCheck",
    "ClaimGroup",
    "ClaimVariant",
    "ConflictResolution",
    "REJECT_MESSAGE",
    "assemble",
    "check_answer_support",
    "check_citations",
    "find_claim_groups",
    "generate_answer",
    "judge_answerability",
    "resolve_conflicts",
    "split_claims",
]
