"""引用校验：编号是否存在，以及哪些引用被实际使用。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tracerag.core.contracts import Citation

_CITATION = re.compile(r"\[(\d+)\]")


@dataclass(frozen=True)
class CitationCheck:
    used: list[int]
    unknown: list[int]
    unused: list[int]

    @property
    def ok(self) -> bool:
        return not self.unknown


def check_citations(answer: str, citations: list[Citation]) -> CitationCheck:
    known = {item.index for item in citations}
    used = sorted({int(match) for match in _CITATION.findall(answer)})
    unknown = [index for index in used if index not in known]
    unused = sorted(known - set(used))
    return CitationCheck(used=used, unknown=unknown, unused=unused)


__all__ = ["CitationCheck", "check_citations"]
