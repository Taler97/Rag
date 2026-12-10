"""从语料冷启动第一批金标候选。

新用户装完、注入语料之后，手上没有任何 qrels：`eval-l1` / `probe` 都要求
"每条 query 对应一个正确块"。这里补的就是这一步——**从语料里长出候选金标**。

流程：抽样 chunk → 让模型只依据该块出题 → 用这个问题检索 → 源块是否在 top-k。

三个必须写清的边界：

1. **合成问题天然自证**：问题源自那段文字，检索回来当然容易命中。所以
   ``accepted`` 只代表"这条 query 能回捞到它的出处"，**不代表语料质量**。
   它适合做同集相对回归（升级前后跑同一套），不能对外宣称准确率。
2. **输出仍是 chunk_id 锚定**：可立刻喂 ``eval-l1``；一旦重建索引就要迁 locator
   （``doc_content_hash + page``），否则金标会失效（ADR-0005）。
3. 每条都标 ``synthetic: true``，人工确认后改 ``accepted`` 并把 synthetic 置 false，
   才是真金标。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import Connection

from tracerag.core.config import Settings
from tracerag.prompts import get_prompt
from tracerag.providers.embedding import Embedder
from tracerag.providers.llm import Generator
from tracerag.providers.rerank import Reranker
from tracerag.retrieval import retrieve

_USER = """片段：
{text}

请写 1 个用户会真的问的问题。要求：
- 答案必须完全落在这段片段里；
- 不要照抄片段标题或第一句；
- **不要**就作者、邮箱、联系方式、版权、页码、期刊名这类元信息出题；
- 优先问内容性事实：定义、数值、条件、流程、结论、适用范围；
- 一句话，不超过 40 字。

只输出 JSON：{{"question": "..."}}"""


@dataclass(frozen=True)
class GoldCandidate:
    query: str
    chunk_id: str
    doc_id: str
    page: int
    rank: int | None
    accepted: bool
    synthetic: bool = True

    def to_row(self, model: str) -> dict[str, Any]:
        row = asdict(self)
        row["model"] = model
        row["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        return row


def build_messages(text: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": get_prompt("gold")},
        {"role": "user", "content": _USER.format(text=text.strip()[:1200])},
    ]


def parse_question(raw: str) -> str | None:
    """从模型输出里取问题；容忍代码围栏与多余说明。"""
    import json
    import re

    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if 0 <= start < end:
        try:
            payload = json.loads(cleaned[start : end + 1])
            question = str(payload.get("question", "")).strip()
            # JSON 解析成功就以它为准：question 为空说明模型没出题，不要退回去把
            # 整段 JSON 当一个"问题"。
            return question or None
        except (ValueError, TypeError):
            pass
    lines = cleaned.splitlines()
    if not lines:
        return None
    first = lines[0].strip().strip('"').strip("'")
    return first or None


def sample_chunks(
    conn: Connection[dict], *, per_doc: int = 1, limit: int | None = None, min_chars: int = 80
) -> list[dict[str, Any]]:
    """每个文档取前 ``per_doc`` 个子块；跳过已删除文档与过短的块。"""
    rows = conn.execute(
        """
        SELECT c.chunk_id, c.doc_id, c.page_from, c.text
        FROM rag.chunks c
        JOIN rag.documents d ON d.doc_id = c.doc_id
        WHERE NOT c.is_parent AND d.status <> 'deleted' AND length(c.text) >= %s
        ORDER BY c.doc_id, c.idx
        """,
        (min_chars,),
    ).fetchall()

    picked: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for row in rows:
        doc_id = str(row["doc_id"])
        if seen.get(doc_id, 0) >= per_doc:
            continue
        seen[doc_id] = seen.get(doc_id, 0) + 1
        picked.append(dict(row))
        if limit is not None and len(picked) >= limit:
            break
    return picked


def bootstrap(
    conn: Connection[dict],
    *,
    settings: Settings,
    embedder: Embedder,
    generator: Generator,
    reranker: Reranker | None = None,
    per_doc: int = 1,
    limit: int | None = None,
    top_k: int = 10,
    min_chars: int = 80,
) -> tuple[list[GoldCandidate], str]:
    """抽样出题 → 检索回捞 → 记录源块名次；返回（候选列表, 模型名）。"""
    samples = sample_chunks(conn, per_doc=per_doc, limit=limit, min_chars=min_chars)
    model = str(getattr(generator, "model_id", "") or getattr(generator, "model", ""))

    candidates: list[GoldCandidate] = []
    for sample in samples:
        raw = generator.complete(
            build_messages(str(sample["text"])), temperature=0.2, max_tokens=200
        )
        question = parse_question(raw)
        if not question:
            continue
        result = retrieve(
            conn,
            query=question,
            embedder=embedder,
            reranker=reranker,
            settings=settings,
            top_k=top_k,
        )
        ids = [item.chunk_id for item in result.evidence]
        source = str(sample["chunk_id"])
        rank = ids.index(source) + 1 if source in ids else None
        candidates.append(
            GoldCandidate(
                query=question,
                chunk_id=source,
                doc_id=str(sample["doc_id"]),
                page=int(sample["page_from"]),
                rank=rank,
                accepted=rank is not None,
            )
        )

    return candidates, model
