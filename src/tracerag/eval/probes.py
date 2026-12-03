"""语料增长探针：固定 query 集，比较扩容前后的检索指标与延迟。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from psycopg import Connection

from tracerag.core.config import Settings
from tracerag.providers.embedding import build_embedder
from tracerag.providers.rerank import build_reranker
from tracerag.retrieval import retrieve


@dataclass(frozen=True)
class ProbeCase:
    query: str
    gold_chunk_ids: list[str]


def load_probes(path: str | Path) -> list[ProbeCase]:
    cases: list[ProbeCase] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        gold = item.get("gold_chunk_ids") or [item.get("chunk_id")]
        clean = [str(value) for value in gold if value]
        if not item.get("query") or not clean:
            raise ValueError(f"probe 缺少 query/gold: {item}")
        cases.append(ProbeCase(query=str(item["query"]), gold_chunk_ids=clean))
    return cases


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def corpus_stats(conn: Connection[dict]) -> dict[str, int]:
    row = conn.execute(
        "SELECT (SELECT count(*) FROM rag.documents) AS documents, "
        "(SELECT count(*) FROM rag.chunks) AS chunks"
    ).fetchone()
    if row is None:
        return {"documents": 0, "chunks": 0}
    return {"documents": int(row["documents"]), "chunks": int(row["chunks"])}


def run_probes(
    conn: Connection[dict],
    cases: list[ProbeCase],
    settings: Settings,
    *,
    top_k: int = 8,
) -> dict[str, object]:
    embedder = build_embedder(settings)
    reranker = build_reranker(settings)
    hits1 = 0
    hits5 = 0
    latencies: list[float] = []
    rows: list[dict[str, object]] = []
    for case in cases:
        result = retrieve(
            conn,
            query=case.query,
            embedder=embedder,
            reranker=reranker,
            settings=settings,
            top_k=top_k,
        )
        ids = [item.chunk_id for item in result.evidence]
        gold = set(case.gold_chunk_ids)
        hits1 += int(bool(gold & set(ids[:1])))
        hits5 += int(bool(gold & set(ids[:5])))
        latencies.append(float(result.latency_ms.get("total_ms", 0.0)))
        rows.append({"query": case.query, "gold": case.gold_chunk_ids, "top": ids[:5]})
    n = len(cases)
    return {
        "n": n,
        "hit@1": round(hits1 / n, 4) if n else 0.0,
        "hit@5": round(hits5 / n, 4) if n else 0.0,
        "p95_ms": round(_p95(latencies), 2),
        "corpus": corpus_stats(conn),
        "cases": rows,
    }


def compare_probe(
    baseline: dict[str, object],
    current: dict[str, object],
    *,
    max_hit_drop: float = 0.05,
    max_p95_ratio: float = 1.5,
) -> dict[str, object]:
    base_hit = float(str(baseline.get("hit@1", 0.0)))
    now_hit = float(str(current.get("hit@1", 0.0)))
    base_p95 = float(str(baseline.get("p95_ms", 0.0)))
    now_p95 = float(str(current.get("p95_ms", 0.0)))
    hit_drop = round(base_hit - now_hit, 4)
    ratio = round(now_p95 / base_p95, 3) if base_p95 > 0 else 0.0
    reasons: list[str] = []
    if hit_drop > max_hit_drop:
        reasons.append(f"hit@1 下降 {hit_drop:.3f} > {max_hit_drop}")
    if ratio > max_p95_ratio:
        reasons.append(f"p95 放大 {ratio:.2f}x > {max_p95_ratio}x")
    return {
        "degraded": bool(reasons),
        "hit_drop": hit_drop,
        "p95_ratio": ratio,
        "reasons": reasons,
    }


__all__ = ["ProbeCase", "compare_probe", "corpus_stats", "load_probes", "run_probes"]
