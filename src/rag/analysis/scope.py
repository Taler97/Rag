"""句法 scope 检测 + NLI 的混合关系判定。

核心分工：

- 句法抽 frame（限定语 / 中心语 / 谓语 / 否定 / 数字），判断“问的是哪个对象、哪个粒度”；
- 只有同一 scope 才让 NLI 判 entailment / contradiction；
- 不同 scope 交给术语本体（part-of / sibling），不让 NLI 把粒度差异误判成矛盾。

当前是规则版中文 frame extractor，不依赖 HanLP/LTP；先验证思路，再接正式句法分析器。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum

from rag.providers.nli import NliClient, NliLabel


class ScopeRelation(StrEnum):
    EXACT = "exact"
    QUERY_NARROWER = "query_narrower"
    QUERY_BROADER = "query_broader"
    SIBLING = "sibling"
    CONTRADICTION = "contradiction"
    UNRELATED = "unrelated"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ScopeFrame:
    head: str
    qualifier: str
    predicate: str
    object: str = ""
    polarity: int = 1
    numbers: tuple[str, ...] = field(default_factory=tuple)
    raw: str = ""


@dataclass(frozen=True)
class ScopeDecision:
    relation: ScopeRelation
    query: ScopeFrame
    evidence: ScopeFrame
    nli_label: str | None = None
    entailment: float = 0.0
    contradiction: float = 0.0
    reason: str = ""


# 先按最长匹配，避免“能量密度”被“密度”截断。
_HEADS = (
    "能量密度",
    "功率密度",
    "循环寿命",
    "压实密度",
    "低温性能",
    "充电速度",
    "续航里程",
    "比容量",
    "热失控",
    "安全性",
    "成本",
    "电压",
    "容量",
    "寿命",
)

# 领域小本体：a -> b 表示 a part_of b。
_PARENTS: dict[str, str] = {
    "正极材料": "电芯",
    "负极材料": "电芯",
    "电解液": "电芯",
    "隔膜": "电芯",
    "电芯": "电池",
    "电池": "电池包",
    "三元材料": "正极材料",
    "磷酸铁锂": "正极材料",
}

_PREDICATES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?P<subj>.+?)由(?P<obj>.+?)决定"), "determine"),
    (re.compile(r"(?P<subj>.+?)取决于(?P<obj>.+?)$"), "determine"),
    (re.compile(r"(?P<subj>.+?)受(?P<obj>.+?)影响"), "affect"),
    (re.compile(r"(?P<subj>.+?)和(?P<obj>.+?)有关"), "relate"),
)

_NUM_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])")
_NEG_RE = re.compile(r"(?:不|没有|并非|未|无)(?:由|会|能|是|被)?")


def _clean(text: str) -> str:
    return re.sub(r"\s+", "", text or "").strip("？?。.!！；;")


def _split_subject(subject: str) -> tuple[str, str]:
    subject = subject.strip().rstrip("的")
    for head in _HEADS:
        if subject.endswith(head):
            qualifier = subject[: -len(head)].rstrip("的").strip()
            return qualifier, head
    if "的" in subject:
        qualifier, head = subject.rsplit("的", 1)
        return qualifier.strip(), head.strip()
    return "", subject


def extract_scope(text: str) -> ScopeFrame:
    raw = _clean(text)
    polarity = -1 if _NEG_RE.search(raw) else 1
    numbers = tuple(dict.fromkeys(_NUM_RE.findall(raw)))
    for pattern, predicate in _PREDICATES:
        match = pattern.search(raw)
        if match is None:
            continue
        subject = match.group("subj")
        if subject.endswith("并非"):  # “并非由”
            subject = subject[:-2]
        elif subject.endswith("不"):  # “不由 / 不取决于 / 不受”
            subject = subject[:-1]
        qualifier, head = _split_subject(subject)
        return ScopeFrame(
            head=head,
            qualifier=normalize_term(qualifier),
            predicate=predicate,
            object=match.group("obj").strip(),
            polarity=polarity,
            numbers=numbers,
            raw=raw,
        )
    # 没有谓词的短句：尽量按“X的Y”抽 subject，至少能比较主语。
    qualifier, head = _split_subject(raw)
    return ScopeFrame(
        head=head,
        qualifier=normalize_term(qualifier),
        predicate="unknown",
        polarity=polarity,
        numbers=numbers,
        raw=raw,
    )


def normalize_term(term: str) -> str:
    value = re.sub(r"\s+", "", term or "").strip("的")
    aliases = {
        "正极": "正极材料",
        "负极": "负极材料",
        "三元": "三元材料",
        "铁锂": "磷酸铁锂",
    }
    return aliases.get(value, value)


def is_part_of(child: str, parent: str) -> bool:
    current = normalize_term(child)
    target = normalize_term(parent)
    seen: set[str] = set()
    while current and current not in seen:
        if current == target:
            return True
        seen.add(current)
        current = _PARENTS.get(current, "")
    return False


def are_siblings(left: str, right: str) -> bool:
    left = normalize_term(left)
    right = normalize_term(right)
    if not left or not right or left == right:
        return False
    return _PARENTS.get(left) == _PARENTS.get(right) is not None


def _numbers_conflict(left: tuple[str, ...], right: tuple[str, ...]) -> bool:
    return bool(left and right and not set(left) & set(right))


def _mask_numbers(text: str) -> str:
    return _NUM_RE.sub("#", text)


def syntax_relation(query: ScopeFrame, evidence: ScopeFrame) -> ScopeRelation:
    if (
        _numbers_conflict(query.numbers, evidence.numbers)
        and _mask_numbers(query.raw) == _mask_numbers(evidence.raw)
    ):
        return ScopeRelation.CONTRADICTION
    if not query.head or not evidence.head or query.head != evidence.head:
        return ScopeRelation.UNRELATED
    if query.predicate != evidence.predicate:
        return ScopeRelation.UNRELATED
    if query.polarity != evidence.polarity:
        return ScopeRelation.CONTRADICTION
    if _numbers_conflict(query.numbers, evidence.numbers):
        return ScopeRelation.CONTRADICTION
    if query.qualifier == evidence.qualifier:
        return ScopeRelation.EXACT
    if not query.qualifier:
        return ScopeRelation.QUERY_BROADER
    if not evidence.qualifier:
        return ScopeRelation.QUERY_NARROWER
    if is_part_of(query.qualifier, evidence.qualifier):
        return ScopeRelation.QUERY_NARROWER
    if is_part_of(evidence.qualifier, query.qualifier):
        return ScopeRelation.QUERY_BROADER
    if are_siblings(query.qualifier, evidence.qualifier):
        return ScopeRelation.SIBLING
    return ScopeRelation.UNKNOWN


def _is_declarative(text: str) -> bool:
    return not re.search(r"(什么|多少|如何|怎么|为什么|哪|吗|呢|？|\?)", text)


def classify_pair(
    query: str,
    evidence: str,
    *,
    nli: NliClient | None = None,
    threshold: float = 0.5,
) -> ScopeDecision:
    """句法先判 scope；只有 same-scope 且 query 是陈述句时才让 NLI 复核。"""
    q = extract_scope(query)
    e = extract_scope(evidence)
    relation = syntax_relation(q, e)
    if relation not in {ScopeRelation.EXACT, ScopeRelation.CONTRADICTION} or nli is None:
        return ScopeDecision(relation=relation, query=q, evidence=e, reason="syntax")
    if not _is_declarative(query):
        return ScopeDecision(
            relation=relation, query=q, evidence=e, reason="syntax_non_declarative"
        )

    result = nli.classify([(evidence, _clean(query))])[0]
    entailment = float(result.scores.get(NliLabel.ENTAILMENT.value, 0.0))
    contradiction = float(result.scores.get(NliLabel.CONTRADICTION.value, 0.0))
    if result.label is NliLabel.CONTRADICTION and contradiction >= threshold:
        relation = ScopeRelation.CONTRADICTION
    elif result.label is NliLabel.ENTAILMENT and entailment >= threshold:
        relation = ScopeRelation.EXACT
    return ScopeDecision(
        relation=relation,
        query=q,
        evidence=e,
        nli_label=result.label.value,
        entailment=round(entailment, 6),
        contradiction=round(contradiction, 6),
        reason="syntax+nli",
    )


__all__ = [
    "ScopeDecision",
    "ScopeFrame",
    "ScopeRelation",
    "are_siblings",
    "classify_pair",
    "extract_scope",
    "is_part_of",
    "normalize_term",
    "syntax_relation",
]
