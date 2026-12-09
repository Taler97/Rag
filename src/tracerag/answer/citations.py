"""引用校验：编号是否存在，以及哪些引用被实际使用。

只认 ``[n]`` 会漏掉 ``[1,2]`` / ``[3-5]`` 这类写法：模型很容易这样写，
"越界引用" 会恒为 0，幻觉引用完全不被发现。这里把编号列表与区间
展开成单个编号再校验；区间超限时只取两端，避免 ``[1-999999]`` 撑爆校验。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from tracerag.core.contracts import Citation

#: 一个引用单元：``[1]``、``[1,2]``、``[3-5]``、``[1，2]`` 都算。
CITATION_PATTERN = r"\[\d+(?:\s*[,，、\-–—]\s*\d+)*\]"
_CITATION = re.compile(r"\[(\d+(?:\s*[,，、\-–—]\s*\d+)*)\]")
_RANGE = re.compile(r"(\d+)\s*[-–—]\s*(\d+)")
#: 区间展开上限：``[1-999999]`` 这类笔误不该生成一百万个编号。
_MAX_RANGE = 100


def _expand(token: str) -> list[int]:
    """``"1, 2, 4-6"`` → ``[1, 2, 4, 5, 6]``；解析不出的片段忽略。"""
    out: list[int] = []
    for part in re.split(r"[,，、]", token):
        part = part.strip()
        if not part:
            continue
        match = _RANGE.fullmatch(part)
        if match:
            low, high = int(match.group(1)), int(match.group(2))
            if low <= high and high - low <= _MAX_RANGE:
                out.extend(range(low, high + 1))
            else:
                out.extend([low, high])
            continue
        if part.isdigit():
            out.append(int(part))
    return out


def extract_citation_indices(answer: str) -> list[int]:
    """按出现顺序提取并去重，避免同一编号重复计数。"""
    seen: set[int] = set()
    ordered: list[int] = []
    for match in _CITATION.finditer(answer or ""):
        for index in _expand(match.group(1)):
            if index not in seen:
                seen.add(index)
                ordered.append(index)
    return ordered


def strip_citations(text: str) -> str:
    """去掉引用标记，保留正文；用于 claim 切分与 NLI hypothesis。"""
    return _CITATION.sub("", text or "")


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
    used = extract_citation_indices(answer)
    unknown = [index for index in used if index not in known]
    unused = sorted(known - set(used))
    return CitationCheck(used=used, unknown=unknown, unused=unused)


__all__ = [
    "CITATION_PATTERN",
    "CitationCheck",
    "check_citations",
    "extract_citation_indices",
    "strip_citations",
]
