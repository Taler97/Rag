"""问题—证据一致性与冲突检测。"""

from tracerag.analysis.consistency import (
    PairResult,
    Relation,
    find_conflicts,
    is_conflict,
    pair_relation,
)

__all__ = [
    "PairResult",
    "Relation",
    "find_conflicts",
    "is_conflict",
    "pair_relation",
]
