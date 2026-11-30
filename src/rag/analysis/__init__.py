"""问题—证据一致性与冲突检测。"""

from rag.analysis.consistency import (
    PairResult,
    Relation,
    find_conflicts,
    is_conflict,
    pair_relation,
)
from rag.analysis.scope import (
    ScopeDecision,
    ScopeFrame,
    ScopeRelation,
    classify_pair,
    extract_scope,
)

__all__ = [
    "PairResult",
    "Relation",
    "ScopeDecision",
    "ScopeFrame",
    "ScopeRelation",
    "classify_pair",
    "extract_scope",
    "find_conflicts",
    "is_conflict",
    "pair_relation",
]
