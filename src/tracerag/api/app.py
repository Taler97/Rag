"""Query Service：检索 → 可答性闸门 → 生成 → 引用校验。"""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg import sql
from pydantic import BaseModel, Field

from tracerag.answer import (
    REJECT_MESSAGE,
    GatePolicy,
    assemble,
    check_answer_support,
    check_citations,
    generate_answer,
    judge_answerability,
)
from tracerag.core.config import Settings, get_settings
from tracerag.core.contracts import AnswerSupport, Citation, Evidence, GateDecision, TraceRecord
from tracerag.core.control import assign_arm
from tracerag.eval.attribution import attribute_trace
from tracerag.eval.attribution_deep import attribute_trace_deep
from tracerag.eval.experiments import get_experiment
from tracerag.providers.embedding import build_embedder
from tracerag.providers.llm import Generator, build_generator
from tracerag.providers.nli import build_nli
from tracerag.providers.rerank import build_reranker
from tracerag.retrieval import Source, retrieve_multi
from tracerag.store.db import connect
from tracerag.store.documents import get_active_index_version, get_active_spec
from tracerag.store.schema import EmbeddingDimError, assert_embedding_dim
from tracerag.store.traces import get_trace, write_feedback, write_trace


def _cost_cny(settings: Settings, *usages: dict[str, int]) -> float:
    prompt = sum(int(usage.get("prompt_tokens", usage.get("input_tokens", 0))) for usage in usages)
    completion = sum(
        int(usage.get("completion_tokens", usage.get("output_tokens", 0))) for usage in usages
    )
    cost = (
        prompt / 1000 * settings.models.llm.input_price_per_1k
        + completion / 1000 * settings.models.llm.output_price_per_1k
    )
    return round(cost, 6)


class QueryRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int | None = Field(default=None, ge=1, le=50)
    session_id: str | None = None
    #: 只在指定文档内检索；空表示全库。
    doc_ids: list[str] | None = None
    #: 内部调用方（demo BFF）传入的用户标识；用于检索该用户自己的上传文档。
    user_id: str | None = None


class CitationCheckOut(BaseModel):
    used: list[int]
    unknown: list[int]
    unused: list[int]
    ok: bool


class QueryResponse(BaseModel):
    request_id: UUID
    arm: str = "control"
    experiment_id: str | None = None
    config_version: str
    answer: str
    gate: GateDecision
    citations: list[Citation]
    citation_check: CitationCheckOut
    support: AnswerSupport | None = None
    evidence: list[Evidence]
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    latency_ms: dict[str, float]
    cost_cny: float = 0.0


class FeedbackRequest(BaseModel):
    request_id: UUID
    type: str
    value: str
    reason: str | None = None
    comment: str | None = None


class DeepAttributionRequest(BaseModel):
    gold_chunk_ids: list[str] = Field(min_length=1)
    gold_answer: str | None = None


logger = logging.getLogger(__name__)


def _assert_embedding_dim(settings: Settings) -> None:
    """启动时核对向量列维度。

    不一致直接拒绝启动（否则每条查询都会返回数据库维度错误，很难排查）；
    数据库暂时连不上只告警，避免把"库抖动"升级成"服务起不来"。
    """
    try:
        with connect(settings.database.dsn) as conn:
            assert_embedding_dim(conn, settings.models.embedding.dim)
    except EmbeddingDimError:
        raise
    except Exception as exc:  # noqa: BLE001 - 启动期不因数据库不可达而崩溃
        logger.warning("跳过向量维度校验（数据库不可达）：%s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    app.state.settings = settings
    _assert_embedding_dim(settings)
    app.state.embedder = build_embedder(settings)
    app.state.reranker = build_reranker(settings)
    app.state.generator, app.state.generator_error = _safe_build_generator(settings)
    app.state.nli = build_nli(settings)
    yield


app = FastAPI(title="traceRag Query", version="0.2.0", lifespan=lifespan)


def _safe_build_generator(settings: Settings) -> tuple[Generator | None, str | None]:
    """构造生成器；缺 key 时降级为 None 而不是让进程起不来。

    目标是把"没配 LLM"从**启动失败**（容器崩溃循环，用户只看到 exited）
    变成**可诊断的运行期错误**：/health 仍然可用并如实报告，
    /v1/query 返回 503 且 detail 里直接给出修法。
    """
    try:
        return build_generator(settings), None
    except RuntimeError as exc:
        return None, str(exc)


def _settings() -> Settings:
    return get_settings()


@app.get("/health")
def health() -> dict[str, object]:
    settings = _settings()
    return {
        "status": "ok",
        "service": "query",
        "embedding": settings.models.embedding.model,
        "rerank": settings.models.rerank.model,
        "llm": settings.models.llm.model,
        "llm_ready": getattr(app.state, "generator", None) is not None,
    }


#: Prometheus 指标。网关通过 /metrics/query 把它们代理出去，方便单一抓取目标。
_QUERY_TOTAL = Counter(
    "tracerag_query_total", "查询次数（按闸门判决）", ["verdict"]
)
_QUERY_LATENCY = Histogram(
    "tracerag_query_latency_seconds",
    "端到端查询延迟",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0),
)
_QUERY_COST = Counter("tracerag_query_cost_cny_total", "累计估算成本（CNY）")
_CITATION_TOTAL = Counter(
    "tracerag_citation_check_total", "引用校验结果", ["ok"]
)


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/query", response_model=QueryResponse)
def query(
    body: QueryRequest,
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> QueryResponse:
    settings = _settings()
    request_id = UUID(x_request_id) if x_request_id else uuid4()
    embedder = app.state.embedder
    reranker = app.state.reranker
    generator = app.state.generator
    nli = getattr(app.state, "nli", None)
    if generator is None:
        raise HTTPException(
            status_code=503,
            detail=(
                "LLM 未配置：" + (getattr(app.state, "generator_error", None) or "unknown")
                + "。请设置 DEEPSEEK_API_KEY（或改 TRACERAG_MODELS__LLM__PROVIDER），"
                "或用 docker-compose.demo.yml 离线跑通链路。"
            ),
        )

    try:
        conn = connect(settings.database.dsn)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc

    user_id = (body.user_id or "").strip() or None
    user_conn = None
    if user_id and settings.database.user_dsn:
        try:
            user_conn = connect(settings.database.user_dsn)
        except Exception as exc:
            conn.close()
            raise HTTPException(
                status_code=503, detail=f"user database unavailable: {exc}"
            ) from exc

    try:
        arm = "control"
        experiment_id = None
        if settings.canary.enabled and settings.canary.experiment_id:
            experiment = get_experiment(conn, settings.canary.experiment_id)
            if experiment is not None and experiment.get("decision") == "running":
                experiment_id = settings.canary.experiment_id
                arm = assign_arm(str(request_id), experiment_id, settings.canary.ratio)
                if arm == "treatment":
                    settings = settings.model_copy(deep=True)
                    settings.retrieval.rerank_fusion = (
                        settings.canary.treatment_rerank_fusion
                    )
        started = perf_counter()
        doc_ids = body.doc_ids or None
        if doc_ids:
            unique = list(dict.fromkeys(doc_ids))
            if len(unique) > 50:
                raise HTTPException(status_code=422, detail="doc_ids 最多 50 个")
            known = conn.execute(
                """
                SELECT count(*)::int AS n
                  FROM rag.documents
                 WHERE doc_id = ANY(%s)
                   AND coalesce(status, '') <> 'archived'
                """,
                (unique,),
            ).fetchone()
            found = int(known["n"]) if known is not None else 0
            if user_conn is not None:
                own = user_conn.execute(
                    """
                    SELECT count(*)::int AS n
                      FROM rag.documents
                     WHERE doc_id = ANY(%s) AND owner_id = %s
                       AND coalesce(status, '') <> 'archived'
                    """,
                    (unique, user_id),
                ).fetchone()
                found += int(own["n"]) if own is not None else 0
            if found != len(unique):
                raise HTTPException(status_code=422, detail="doc_ids 包含不存在或已下架的文档")
            doc_ids = unique
        sources = [Source(conn)]
        if user_conn is not None:
            sources.append(Source(user_conn, owner_id=user_id))
        retrieval = retrieve_multi(
            sources,
            query=body.query,
            embedder=embedder,
            reranker=reranker,
            settings=settings,
            top_k=body.top_k,
            doc_ids=doc_ids,
        )
        evidence = retrieval.evidence
        retrieval_latency = retrieval.latency_ms
        gate = judge_answerability(
            generator,
            body.query,
            evidence,
            policy=GatePolicy.from_config(settings.gate),
            max_items=settings.gate.evidence_max_items,
            budget_tokens=settings.gate.evidence_budget_tokens,
        )
        gate_usage = dict(getattr(generator, "last_usage", {}) or {})
        gated = perf_counter()

        if gate.verdict.value == "none":
            answer = REJECT_MESSAGE
            citations: list[Citation] = []
            assembled_text = ""
            answer_usage: dict[str, int] = {}
        else:
            assembled = assemble(
                evidence,
                budget_tokens=settings.retrieval.context_budget,
                max_items=settings.retrieval.max_items,
            )
            citations = assembled.citations
            assembled_text = assembled.text
            answer = generate_answer(
                generator,
                body.query,
                assembled_text,
                partial=gate.verdict.value == "partial",
            )
            answer_usage = dict(getattr(generator, "last_usage", {}) or {})
        generated = perf_counter()
        check = check_citations(answer, citations)
        support = None
        support_started = perf_counter()
        if nli is not None and settings.nli.online and answer and citations:
            try:
                support = check_answer_support(
                    nli,
                    answer,
                    citations,
                    evidence,
                    threshold=settings.nli.support_threshold,
                )
            except Exception:
                support = None
        support_ended = perf_counter()

        spec_id = get_active_spec(conn) or embedder.spec.spec_id
        index_version = get_active_index_version(conn, spec_id)
        latency = {
            **retrieval_latency,
            "gate_ms": round((gated - started - retrieval_latency["total_ms"] / 1000) * 1000, 2),
            "generate_ms": round((generated - gated) * 1000, 2),
            "support_ms": round((support_ended - support_started) * 1000, 2),
            "total_ms": round((support_ended - started) * 1000, 2),
        }
        candidates_payload = [
            {
                "chunk_id": item.chunk_id,
                "doc_id": item.doc_id,
                "idx": item.idx,
                "page_from": item.page_from,
                "page_to": item.page_to,
                "vec_score": item.vec_score,
                "lex_score": item.lex_score,
                "rrf_score": item.rrf_score,
                "rerank_score": next(
                    (
                        selected.rerank_score
                        for selected in retrieval.evidence
                        if selected.chunk_id == item.chunk_id
                    ),
                    None,
                ),
            }
            for item in retrieval.candidates
        ]
        cost_cny = _cost_cny(settings, gate_usage, answer_usage)
        trace = TraceRecord(
            request_id=request_id,
            session_id=body.session_id,
            arm=arm,
            experiment_id=experiment_id,
            query=body.query,
            config_version=settings.config_version,
            index_version=index_version,
            candidates=candidates_payload,
            gate=gate,
            context=[
                {
                    "chunk_id": item.chunk_id,
                    "rank": index,
                    "page_from": item.page_from,
                    "parent_id": item.parent_id,
                }
                for index, item in enumerate(evidence, start=1)
            ],
            answer=answer,
            citations=citations,
            support=support,
            latency_ms=latency,
            cost_cny=cost_cny,
        )
        write_trace(conn, trace)
        conn.commit()
    except RuntimeError as exc:
        conn.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        conn.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if user_conn is not None:
            user_conn.close()
        conn.close()

    _QUERY_TOTAL.labels(verdict=gate.verdict.value).inc()
    _QUERY_LATENCY.observe(latency["total_ms"] / 1000)
    _QUERY_COST.inc(cost_cny)
    _CITATION_TOTAL.labels(ok="true" if check.ok else "false").inc()

    return QueryResponse(
        request_id=request_id,
        arm=arm,
        experiment_id=experiment_id,
        config_version=settings.config_version,
        answer=answer,
        gate=gate,
        citations=citations,
        citation_check=CitationCheckOut(
            used=check.used,
            unknown=check.unknown,
            unused=check.unused,
            ok=check.ok,
        ),
        support=support,
        evidence=evidence,
        candidates=candidates_payload,
        latency_ms=latency,
        cost_cny=cost_cny,
    )


@app.post("/v1/feedback")
def feedback(body: FeedbackRequest) -> dict[str, int]:
    settings = _settings()
    with connect(settings.database.dsn) as conn:
        feedback_id = write_feedback(
            conn,
            body.request_id,
            type=body.type,
            value=body.value,
            reason=body.reason,
            comment=body.comment,
        )
        conn.commit()
    return {"feedback_id": feedback_id}


@app.get("/v1/traces/{request_id}", response_model=TraceRecord)
def trace(request_id: UUID) -> TraceRecord:
    settings = _settings()
    with connect(settings.database.dsn) as conn:
        record = get_trace(conn, request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="trace not found")
    return record


@app.get("/v1/traces/{request_id}/attribution")
def trace_attribution(
    request_id: UUID,
    gold: Annotated[list[str] | None, Query()] = None,
) -> dict[str, object]:
    settings = _settings()
    with connect(settings.database.dsn) as conn:
        record = get_trace(conn, request_id)
    if record is None:
        raise HTTPException(status_code=404, detail="trace not found")
    return asdict(attribute_trace(record, gold_chunk_ids=gold or []))


@app.post("/v1/traces/{request_id}/attribution/deep")
def trace_attribution_deep(
    request_id: UUID, body: DeepAttributionRequest
) -> dict[str, object]:
    settings = _settings()
    with connect(settings.database.dsn) as conn:
        record = get_trace(conn, request_id)
        if record is None:
            raise HTTPException(status_code=404, detail="trace not found")
        result = attribute_trace_deep(
            conn,
            record,
            generator=app.state.generator,
            gold_chunk_ids=body.gold_chunk_ids,
            gold_answer=body.gold_answer,
            gate_threshold=settings.gate.threshold,
            max_items=settings.retrieval.max_items,
            budget_tokens=settings.retrieval.context_budget,
        )
    return asdict(result)


@app.get("/v1/chunks/{chunk_id}")
def chunk_source(chunk_id: str, context: int = 1) -> dict[str, object]:
    """按引用（chunk_id）还原原文：章节/页码/字符区间 + 上下文块。"""
    from tracerag.store.documents import get_chunk_source

    settings = _settings()
    with connect(settings.database.dsn) as conn:
        payload = get_chunk_source(conn, chunk_id, context=context)
    if payload is None:
        raise HTTPException(status_code=404, detail=f"chunk 不存在: {chunk_id}")
    return payload


def _list_documents(conn, *, owner_id: str | None) -> list[dict[str, object]]:
    where = sql.SQL("")
    params: list[object] = []
    if owner_id is not None:
        where = sql.SQL("AND d.owner_id = %s")
        params.append(owner_id)
    rows = conn.execute(
        sql.SQL(
            """
            SELECT d.doc_id,
                   d.title,
                   d.source_uri,
                   d.source_original_uri,
                   d.mime,
                   d.page_count,
                   d.owner_id,
                   d.created_at,
                   count(c.chunk_id)::int AS chunks,
                   (SELECT left(c2.text, 180)
                      FROM rag.chunks c2
                     WHERE c2.doc_id = d.doc_id
                     ORDER BY c2.idx
                     LIMIT 1) AS preview
              FROM rag.documents d
              LEFT JOIN rag.chunks c ON c.doc_id = d.doc_id
             WHERE coalesce(d.status, '') <> 'archived'
             {where}
             GROUP BY d.doc_id, d.title, d.source_uri, d.source_original_uri, d.mime,
                      d.page_count, d.owner_id, d.created_at
             ORDER BY d.source_uri
            """
        ).format(where=where),
        params,
    ).fetchall()
    return [dict(row) for row in rows]


@app.get("/v1/documents")
def documents(user_id: str | None = Query(default=None)) -> list[dict[str, object]]:
    """文档清单：公共语料 + 该用户自己的上传（需配置 user_dsn）。"""
    settings = _settings()
    items: list[dict[str, object]] = []
    with connect(settings.database.dsn) as conn:
        items.extend(_list_documents(conn, owner_id=None))
    if user_id and settings.database.user_dsn:
        with connect(settings.database.user_dsn) as user_conn:
            items.extend(_list_documents(user_conn, owner_id=user_id))
    return items


@app.get("/v1/documents/{doc_id}")
def document(doc_id: str, user_id: str | None = Query(default=None)) -> dict[str, object]:
    """单份文档的 chunk 文本；用户文档只对属主可见。"""
    settings = _settings()
    candidates: list[tuple[str, str | None]] = []
    if user_id and settings.database.user_dsn:
        candidates.append((settings.database.user_dsn, user_id))
    candidates.append((settings.database.dsn, None))

    for dsn, owner in candidates:
        with connect(dsn) as conn:
            if owner is None:
                doc = conn.execute(
                    """
                    SELECT doc_id, title, source_uri, source_original_uri, page_count, mime,
                           parser_id, parser_version, created_at
                      FROM rag.documents
                     WHERE doc_id = %s
                    """,
                    (doc_id,),
                ).fetchone()
            else:
                doc = conn.execute(
                    """
                    SELECT doc_id, title, source_uri, source_original_uri, page_count, mime,
                           parser_id, parser_version, created_at
                      FROM rag.documents
                     WHERE doc_id = %s AND owner_id = %s
                    """,
                    (doc_id, owner),
                ).fetchone()
            if doc is None:
                continue
            chunks = conn.execute(
                """
                SELECT chunk_id, idx, text, page_from, page_to, section_path, is_parent
                  FROM rag.chunks
                 WHERE doc_id = %s
                 ORDER BY idx
                """,
                (doc_id,),
            ).fetchall()
        return {"document": dict(doc), "chunks": [dict(row) for row in chunks]}
    raise HTTPException(status_code=404, detail="document not found")


class DocumentRenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    #: 内部调用方（demo BFF）带上用户标识时，只允许改自己的文档。
    user_id: str | None = None


@app.patch("/v1/documents/{doc_id}")
def rename_document(doc_id: str, body: DocumentRenameRequest) -> dict[str, object]:
    """改文档标题；带 user_id 时先试用户库（只能改自己的），再落到公共库。"""
    settings = _settings()
    title = body.title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="标题不能为空")
    targets: list[tuple[str, str | None]] = []
    if body.user_id and settings.database.user_dsn:
        targets.append((settings.database.user_dsn, body.user_id))
    targets.append((settings.database.dsn, None))
    for dsn, owner in targets:
        with connect(dsn) as conn:
            if owner:
                row = conn.execute(
                    "UPDATE rag.documents SET title = %s"
                    " WHERE doc_id = %s AND owner_id = %s RETURNING doc_id",
                    (title, doc_id, owner),
                ).fetchone()
            else:
                row = conn.execute(
                    "UPDATE rag.documents SET title = %s WHERE doc_id = %s RETURNING doc_id",
                    (title, doc_id),
                ).fetchone()
        if row is not None:
            return {"doc_id": doc_id, "title": title}
    raise HTTPException(status_code=404, detail="document not found")


_DOC_ID_RE = re.compile(r"doc_[0-9a-fA-F]{6,32}")
_SUFFIX_BY_MIME = {
    "application/pdf": ".pdf",
    "text/markdown": ".md",
    "text/plain": ".txt",
}
_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\r\n]+')


def _safe_source(root: Path, doc_id: str) -> Path | None:
    """只在 ``<root>/<doc_id>.pdf`` 与 ``<root>/<doc_id>/source/*`` 里找原文。"""
    candidates = [root / f"{doc_id}.pdf"]
    archived = root / doc_id / "source"
    if archived.is_dir():
        candidates.extend(sorted(p for p in archived.iterdir() if p.is_file()))
    resolved_root = root.resolve()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved.is_file() and resolved.is_relative_to(resolved_root):
            return resolved
    return None


def _download_name(title: str, path: Path, mime: str | None) -> str:
    stem = _UNSAFE_FILENAME.sub(" ", title or path.stem).strip()[:80] or path.stem
    suffix = _SUFFIX_BY_MIME.get((mime or "").lower()) or path.suffix or ".bin"
    return f"{stem}{suffix}"


@app.get("/v1/documents/{doc_id}/file")
def document_file(doc_id: str, user_id: str | None = Query(default=None)) -> FileResponse:
    """下载原文；文件名用文档标题，不暴露 doc_id。用户文档只对属主可见。"""
    if not _DOC_ID_RE.fullmatch(doc_id):
        raise HTTPException(status_code=404, detail="document not found")
    settings = _settings()
    candidates: list[tuple[str, str | None]] = []
    if user_id and settings.database.user_dsn:
        candidates.append((settings.database.user_dsn, user_id))
    candidates.append((settings.database.dsn, None))

    doc = None
    for dsn, owner in candidates:
        with connect(dsn) as conn:
            if owner is None:
                row = conn.execute(
                    "SELECT doc_id, title, mime FROM rag.documents WHERE doc_id = %s",
                    (doc_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT doc_id, title, mime FROM rag.documents "
                    "WHERE doc_id = %s AND owner_id = %s",
                    (doc_id, owner),
                ).fetchone()
        if row is not None:
            doc = row
            break
    if doc is None:
        raise HTTPException(status_code=404, detail="document not found")
    path = _safe_source(settings.storage.root, doc_id)
    if path is None:
        raise HTTPException(status_code=404, detail="原文未归档")
    return FileResponse(
        path,
        media_type=str(doc["mime"] or "application/octet-stream"),
        filename=_download_name(str(doc["title"] or ""), path, doc["mime"]),
        content_disposition_type="attachment",
    )
