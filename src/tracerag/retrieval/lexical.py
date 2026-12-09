"""BM25 词法召回：分词与打分。

为什么不用 Postgres 内置的 ``ts_rank_cd``：那不是 BM25，且中文需要分词扩展
（``zhparser``），而这里要求"装完就能用、不加扩展"。

存储形态：``rag.chunk_terms`` 存每个子块的词频（jsonb，GIN 索引），查询时用
``terms ?| 查询词`` 走索引取出候选，再在进程内按标准 BM25 打分。这样：
- 不需要把全库文本装进内存（``rank_bm25`` 的做法）；
- 也不需要数据库扩展；
- 打分公式是标准 BM25（k1/b 可配），不是近似。

**分词规则**（确定性、无词典依赖）：
- 中日韩字符切**二元组**（CJK 检索的通行做法，不需要分词词典，也不会切错词）；
- 拉丁字母与数字按词切，统一小写。
这样"正当防卫"→ 正当/当防/防卫，"Criminal Law"→ criminal/law。
"""

from __future__ import annotations

import math
import re
from collections import Counter

_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_WORD = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """文本 → 词项列表（可重复）。"""
    lowered = (text or "").lower()
    tokens: list[str] = []
    for match in _CJK.finditer(lowered):
        segment = match.group(0)
        if len(segment) == 1:
            tokens.append(segment)
        else:
            tokens.extend(segment[i : i + 2] for i in range(len(segment) - 1))
    tokens.extend(_WORD.findall(lowered))
    return tokens


def term_frequencies(text: str) -> dict[str, int]:
    return dict(Counter(tokenize(text)))


def bm25_scores(
    query_terms: list[str],
    documents: list[tuple[str, int, dict[str, int]]],
    *,
    document_frequencies: dict[str, int],
    total_documents: int,
    average_length: float,
    k1: float = 1.2,
    b: float = 0.75,
) -> dict[str, float]:
    """对候选集算 BM25 分；``documents`` 是 (chunk_id, 长度, 词频表)。

    标准公式：

    ``score = Σ idf(t) · tf·(k1+1) / (tf + k1·(1 - b + b·dl/avgdl))``

    ``idf(t) = ln(1 + (N - df + 0.5) / (df + 0.5))``（恒正，避免 df 大于 N 时出现负分）。
    """
    if not query_terms or not documents:
        return {}

    unique_terms = list(dict.fromkeys(query_terms))
    idf: dict[str, float] = {}
    for term in unique_terms:
        df = document_frequencies.get(term, 0)
        idf[term] = math.log(1.0 + (total_documents - df + 0.5) / (df + 0.5))

    safe_avg = average_length if average_length > 0 else 1.0
    scores: dict[str, float] = {}
    for chunk_id, length, frequencies in documents:
        score = 0.0
        norm = k1 * (1.0 - b + b * (length or 0) / safe_avg)
        for term in unique_terms:
            tf = frequencies.get(term)
            if not tf:
                continue
            score += idf[term] * (tf * (k1 + 1.0)) / (tf + norm)
        if score:
            scores[chunk_id] = score
    return scores


__all__ = ["bm25_scores", "term_frequencies", "tokenize"]
